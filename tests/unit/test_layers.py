"""
tests/unit/test_layers.py

Unit tests for the Phase 0.10b layers and coordinator, DB-free.

Eleven tests cover the §0.6 tick split: the fast layer writes only intero and
viability_margin and does NOT touch medium fields (F_t/valence/gains/
sleep_pressure) nor flood the store; the medium layer appends F_t/valence/gains/
sleep_pressure (accumulation) and PE (never None) and records external PE only
via record_prediction_errors; the layers communicate through the store (fast is
pure, medium reads+writes); the medium tick gates sleep by the §8.8 triggers
(full by sleep_pressure_trigger, micro by the interval + force delta or the
absolute trigger) so PROTECTION runs micro-sleep and STABILITY runs full sleep
only when due; the slow layer is a no-op for sleep; the fast interval depends
on the mode only; layers do not import each other (AST); external PE is
weighted by trust; and the coordinator starts/stops three daemon threads
cleanly. The StateStore is replaced by a duck-typed mock (as in 0.10a).
"""

import ast
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest

from homeostatic_core.controller import RuleController
from homeostatic_core.coregulation import CoregulationManager
from homeostatic_core.endogenous import EndogenousActivity
from homeostatic_core.gains import GainSystem
from homeostatic_core.genome_registry import GenomeRegistry
from homeostatic_core.layers.coordinator import LayerCoordinator
from homeostatic_core.layers.fast_layer import FastLayer
from homeostatic_core.layers.medium_layer import MediumLayer
from homeostatic_core.layers.slow_layer import SlowLayer
from homeostatic_core.modes import ModeSystem
from homeostatic_core.predictor import HeuristicTransition
from homeostatic_core.trust_scorer import TrustScorer
from homeostatic_core.types import (
    Action,
    CoreAction,
    GainVector,
    Mode,
    PredictionError,
    ShieldResult,
    SleepReport,
    StateVector,
    Valence,
    ValenceLabel,
)
from homeostatic_core.valence import ValenceComputer
from homeostatic_core.viability_shield import ViabilityShield

if TYPE_CHECKING:  # Тип StateStore нужен только Pylance; в рантайме используется мок.
    from homeostatic_core.state_store import StateStore


# Корень исходников для AST-теста импортов между слоями.
SRC_ROOT = Path(__file__).resolve().parents[2] / "src"
_LAYER_MODULES = {"fast_layer", "medium_layer", "slow_layer"}


@pytest.fixture(scope="module")
def genome():
    """Геном ядра из YAML (без живой БД)."""
    registry = GenomeRegistry()
    registry.load_yaml()
    return registry


# ----------------------------------------------------------------------
# Моки (duck-typed, без БД и без реальных датчиков)
# ----------------------------------------------------------------------
class _Rec:
    """Минимальная запись истории: только поля, которые читают слои."""

    def __init__(self, tick, h, g, f_t, valence, mode, pe, event_type, metadata=None):
        self.id = tick
        self.tick = tick
        self.h = h
        self.g = g
        self.F_t = f_t
        self.valence = valence
        self.mode = mode
        self.pe = pe
        self.event_type = event_type
        self.metadata = metadata


class _MockStore:
    """Мок StateStore: read_full_latest/read_latest/write/history + журнал writes."""

    def __init__(self, records=()):
        self._records = list(records)
        self.writes = []
        self.read_calls = 0

    def read_full_latest(self):
        self.read_calls += 1
        return self._records[-1] if self._records else None

    def read_latest(self):
        record = self.read_full_latest()
        return None if record is None else (record.id, record.h)

    def history(self, limit=100):
        return list(reversed(self._records))[:limit]

    def write(self, tick, h, g, F_t, valence, mode, pe, event_type, metadata=None, parent_id=None):
        self._records.append(_Rec(tick, h, g, F_t, valence, mode, pe, event_type, metadata))
        self.writes.append({
            "tick": tick, "h": h, "g": g, "F_t": F_t, "valence": valence,
            "mode": mode, "pe": pe, "event_type": event_type, "metadata": metadata,
        })
        return len(self._records)


class _MockInteroception:
    """Подменяет InteroceptionManager.apply: пишет только intero + margin."""

    def __init__(self, temperature=0.4, margin=0.9):
        self._temperature = temperature
        self._margin = margin
        self.calls = 0

    def apply(self, h, tick):
        self.calls += 1
        return replace(h, intero_cpu_temp=self._temperature, viability_margin=self._margin)


class _MockShield:
    """Мок ViabilityShield: заранее заданный ShieldResult."""

    def __init__(self, blocked=False, violations=()):
        self._blocked = blocked
        self._violations = list(violations)
        self.calls = []

    def check(self, h, action, gains, phase=None):
        self.calls.append((action, phase))
        fallback = Action.WAIT if self._blocked else None
        return ShieldResult(blocked=self._blocked, violations=list(self._violations), fallback_action=fallback)


class _GainsSource:
    """Минимальный источник g_t для medium: get_all() -> GainVector.

    medium-слой берёт живой g7 из контроллера (``controller.gains.get_all()``),
    поэтому мок обязан отдать g_t, а не только ReturnValue из tick().
    """

    def __init__(self, gain_vector):
        self._gain_vector = gain_vector

    def get_all(self):
        return self._gain_vector


class _MockController:
    """Мок RuleController: возвращает фиксированный (action, g, mode, F_t)."""

    def __init__(self, action=Action.WAIT, gains=None, mode=Mode.STABILITY, f_t=0.5):
        self._action = CoreAction(action_type=action, parameters={}, confidence=0.8, reasoning="mock", source="controller")
        self._gains = gains if gains is not None else GainVector()
        self._mode = mode
        self._f_t = f_t
        self.tick_calls = []
        self.last_pe = PredictionError()
        # MediumLayer теперь берёт общий переход контроллера для predicted_next.
        self.heuristic = HeuristicTransition()
        # MediumLayer берёт живой g7 из контроллера (n_twitch = floor(base·g7)).
        self.gains = _GainsSource(self._gains)

    def tick(self, h):
        self.tick_calls.append(h)
        return self._action, self._gains, self._mode, self._f_t

    def compute_prediction_errors(self, h, predicted, actual_user, actual_world):
        pe = PredictionError(
            pe_user=abs(float(predicted["user"]) - float(actual_user)),
            pe_world=abs(float(predicted["world"]) - float(actual_world)),
        )
        self.last_pe = pe
        return pe


# ----------------------------------------------------------------------
# Хелперы сборки слоёв
# ----------------------------------------------------------------------
def _make_fast(genome, interoception, shield=None, gains=None):
    """Собирает FastLayer с моком интероцепции/щита (gains — реальный)."""
    return FastLayer(
        interoception=interoception,
        shield=cast("ViabilityShield", shield if shield is not None else _MockShield()),
        genome=genome,
        gains=gains if gains is not None else GainSystem(genome),
    )


def _make_medium(genome, controller, store, shield=None, endogenous=None):
    """Собирает MediumLayer с реальной валентностью/эндогенной активностью."""
    return MediumLayer(
        controller=controller,
        valence=ValenceComputer(genome),
        shield=cast("ViabilityShield", shield if shield is not None else _MockShield()),
        endogenous=endogenous if endogenous is not None else EndogenousActivity(genome, cast("StateStore", store)),
        state_store=cast("StateStore", store),
        genome=genome,
    )


def _make_slow(genome, store, endogenous=None):
    """Собирает SlowLayer (эндогенная активность по умолчанию реальная)."""
    return SlowLayer(
        endogenous=endogenous if endogenous is not None else EndogenousActivity(genome, cast("StateStore", store)),
        genome=genome,
        state_store=cast("StateStore", store),
    )


class _ThreadFast:
    """Тривиальный fast-слой для smoke-теста координатора."""

    def __init__(self):
        self.calls = 0

    def tick(self, h, tick=0, phase=None):
        self.calls += 1
        return h, ShieldResult(blocked=False)


class _ThreadMedium:
    """Тривиальный medium-слой для smoke-теста координатора."""

    def __init__(self):
        self.calls = 0

    def tick(self, h, tick=0, phase=None):
        self.calls += 1
        return CoreAction(action_type=Action.WAIT, parameters={}, confidence=0.5, reasoning="mock", source="controller")


class _ThreadSlow:
    """Тривиальный slow-слой для smoke-теста координатора."""

    def __init__(self):
        self.calls = 0

    def tick(self, mode, tick=0):
        self.calls += 1
        return SleepReport(mode=mode)


class _MockCoreg:
    """Мок CoregulationManager: считает вызовы update() и возвращает h как есть."""

    def __init__(self):
        self.calls = 0
        self.now_values = []

    def update(self, h, now_ts):
        self.calls += 1
        self.now_values.append(now_ts)
        return h


def _make_coordinator(genome, store):
    """Собирает координатор с тривиальными слоями и реальными genome/gains/modes."""
    return LayerCoordinator(
        fast=cast("FastLayer", _ThreadFast()),
        medium=cast("MediumLayer", _ThreadMedium()),
        slow=cast("SlowLayer", _ThreadSlow()),
        state_store=cast("StateStore", store),
        genome=genome,
        gains=GainSystem(genome),
        modes=ModeSystem(genome),
        coreg=CoregulationManager(),
    )


# ----------------------------------------------------------------------
# Fast-слой (§0.6: только intero + margin)
# ----------------------------------------------------------------------
def test_fast_writes_only_intero_and_margin(genome):
    """fast.tick меняет ТОЛЬКО intero_* и viability_margin, прочее не трогает."""
    fast = _make_fast(genome, _MockInteroception(temperature=0.4, margin=0.9))
    h_in = StateVector(sleep_pressure=0.3, budget_margin=0.7, sigma_user=0.55, coreg_separation=0.2)
    h_out, result = fast.tick(h_in, tick=0)

    # Появились свежие интероцепция и margin.
    assert h_out.intero_cpu_temp == pytest.approx(0.4)
    assert h_out.viability_margin == pytest.approx(0.9)

    # Все прочие поля (включая medium-поля) остались как были.
    for name in StateVector.field_names():
        if name == "viability_margin" or name.startswith("intero_"):
            continue
        assert getattr(h_out, name) == pytest.approx(getattr(h_in, name)), name

    # Щит вызван; WAIT не блокируется инвариантами по умолчанию.
    assert result.blocked is False


def test_fast_does_not_write_medium_fields(genome):
    """fast не пишет medium-поля и не шагает gains (это делает medium)."""
    gains = GainSystem(genome)
    fast = _make_fast(genome, _MockInteroception(), gains=gains)
    h_in = StateVector(sleep_pressure=0.3, budget_margin=0.7)
    gains_before = gains.get_all()

    h_out, _ = fast.tick(h_in, tick=0)

    assert h_out.sleep_pressure == pytest.approx(h_in.sleep_pressure)
    assert h_out.budget_margin == pytest.approx(h_in.budget_margin)
    # Вектор усилений не сдвинулся: fast только читает g_t для щита.
    assert gains.get_all() == gains_before


# ----------------------------------------------------------------------
# Medium-слой (§0.6: F/valence/gains/sp (накопление)/PE) и общение через store
# ----------------------------------------------------------------------
def test_medium_writes_F_valence_gains_sleep_pressure_pe(genome):
    """medium.tick пишет F_t/valence/gains/sleep_pressure/PE (PE — объект, не None)."""
    store = _MockStore()
    controller = _MockController(
        action=Action.WAIT,
        gains=GainVector(threat_gain=0.3),
        mode=Mode.EXPLORATION,
        f_t=0.7,
    )
    medium = _make_medium(genome, controller, store)

    action = medium.tick(StateVector(), tick=0)

    assert store.writes, "medium должен дописать версию состояния"
    written = store.writes[-1]
    assert written["event_type"] == "medium"
    assert isinstance(written["pe"], PredictionError)          # не None
    assert written["pe"] == PredictionError(0.0, 0.0)          # дефолт без референта
    assert written["F_t"] == pytest.approx(0.7)
    assert isinstance(written["valence"], Valence)
    assert isinstance(written["g"], GainVector)
    assert written["g"].threat_gain == pytest.approx(0.3)
    # sleep_pressure накоплен (§8.8, n_replayed=0) и попал в запись.
    assert written["h"].sleep_pressure > 0.0
    assert action.action_type == Action.WAIT


def test_medium_applies_action_effect(genome):
    """Эфферентное замыкание (§8.3): исполненный SELF_PROBE реально снижает
    sigma_self в ЗАПИСАННОМ h, а не только в predicted_next.

    Раньше эффект действия уходил лишь в metadata.predicted_next, и реальное h
    не менялось — группа C застывала на дефолтах (открытая эфферентная дуга).
    """
    store = _MockStore()
    controller = _MockController(action=Action.SELF_PROBE, f_t=0.7)
    medium = _make_medium(genome, controller, store)

    h_in = StateVector(sigma_self=0.50, sigma_meta=0.60)
    medium.tick(h_in, tick=0)

    written = store.writes[-1]
    # SELF_PROBE: sigma_self −0.05·support(sigma_self); при I=0 support=0.80 → −0.04.
    # sigma_meta −0.03 (support не применяется: у sigma_meta нет переменной I).
    assert written["h"].sigma_self == pytest.approx(0.46)
    assert written["h"].sigma_meta == pytest.approx(0.57)
    # Это именно РЕАЛЬНОЕ состояние, а не только предсказание.
    assert written["h"].sigma_self < h_in.sigma_self
    assert written["metadata"]["predicted_next"]["sigma_self"] == pytest.approx(0.46)


def test_medium_efferent_does_not_touch_separation(genome):
    """Эфферентное замыкание переносит sigma, но НЕ трогает coreg_separation.

    Сепарацию чинит coreg.update (время) и notify_contact (реальный контакт),
    а не «вопрос» QUERY_USER: иначе дистресс-починка была бы невозможна.
    """
    store = _MockStore()
    controller = _MockController(action=Action.QUERY_USER, f_t=0.7)
    medium = _make_medium(genome, controller, store)

    h_in = StateVector(sigma_user=0.90, coreg_separation=0.60)
    medium.tick(h_in, tick=0)

    written = store.writes[-1]["h"]
    assert written.sigma_user < 0.90  # sigma_user снижена действием (дуга замкнута)
    assert written.coreg_separation == pytest.approx(0.60)  # сепарация не обнулена


def test_medium_band_entry_bonus_fires_on_sigma_into_band(genome):
    """§5: вход переменной (sigma_self) в полосу даёт +0.2 → valence POSITIVE.

    Прошлая запись держит sigma_self=0.53 (вне полосы, max 0.50). SELF_PROBE
    снижает её до 0.49 (в полосе) → band_entry → бонус +0.2, хотя ΔF=ΔM=0.
    Без фикса band_entry=False и валентность осталась бы NEUTRAL.
    """
    store = _MockStore()
    prev_h = StateVector(
        sigma_self=0.53, sigma_user=0.9, sigma_world=0.7, sigma_meta=1.0
    )
    store.write(
        0, prev_h, GainVector(), 0.7, Valence(0.0, ValenceLabel.NEUTRAL),
        Mode.STABILITY, PredictionError(), "medium",
    )
    controller = _MockController(action=Action.SELF_PROBE, f_t=0.7)
    medium = _make_medium(genome, controller, store)

    medium.tick(prev_h, tick=1)

    written = store.writes[-1]
    # Эфферентное замыкание: 0.53 − 0.05·support(sigma_self)=0.53−0.04=0.49 →
    # переменная вошла в полосу [.., 0.50].
    assert written["h"].sigma_self == pytest.approx(0.49)
    assert written["valence"].label == ValenceLabel.POSITIVE
    assert written["valence"].scalar == pytest.approx(0.2, abs=1e-6)


def test_medium_writes_action_metadata(genome):
    """medium.tick пишет в metadata действие, провенанс и predicted_next.

    Это ключ к восстановлению триплета из журнала версий V001: h_t — это
    h_vector записи, h_next — h_vector следующей версии, а action /
    predicted_next / was_explore теперь лежат в metadata.
    """
    store = _MockStore()
    controller = _MockController(action=Action.WAIT, f_t=0.7)
    medium = _make_medium(genome, controller, store)

    medium.tick(StateVector(sigma_world=0.5), tick=3)

    meta = store.writes[-1]["metadata"]
    assert meta is not None
    assert meta["action"] == "wait"
    assert meta["source"] == "controller"
    assert meta["shield_blocked"] is False
    assert meta["was_explore"] is False
    # predicted_next — полный вектор h (все поля StateVector).
    assert set(meta["predicted_next"]) == set(StateVector.field_names())
    # WAIT в эвристике повышает sleep_pressure — предсказание это отражает.
    assert meta["predicted_next"]["sleep_pressure"] > StateVector(
        sigma_world=0.5
    ).sleep_pressure


def test_medium_metadata_marks_shield_block(genome):
    """При блокировке щита metadata.shield_blocked=True, source="shield", action=fallback."""
    store = _MockStore()
    controller = _MockController(action=Action.CALL_MODEL, f_t=0.7)
    shield = _MockShield(blocked=True, violations=["budget"])
    medium = _make_medium(genome, controller, store, shield=shield)

    medium.tick(StateVector(), tick=0)

    meta = store.writes[-1]["metadata"]
    assert meta["shield_blocked"] is True
    assert meta["source"] == "shield"
    assert meta["action"] == "wait"  # fallback действия CALL_MODEL → WAIT


def test_medium_metadata_marks_outcome_source(genome):
    """metadata.outcome_source помечает исход тика как суррогат эвристики (§8.3).

    На Фазе 0 h_next = HeuristicTransition.predict(h, a) — та же величина, что
    участвовала в G(a), поэтому исход тождествен предсказанию. Метка нужна,
    чтобы Фаза 1.5 не пускала такие триплеты в yoked-допуск (val).
    """
    store = _MockStore()
    controller = _MockController(action=Action.SELF_PROBE, f_t=0.7)
    medium = _make_medium(genome, controller, store)

    medium.tick(StateVector(), tick=0)

    meta = store.writes[-1]["metadata"]
    assert meta["outcome_source"] == "heuristic_surrogate"


def test_medium_efferent_fields_match_transferred(genome):
    """metadata.efferent_fields перечисляет ровно те sigma_*, что перенесены.

    Эфферентная дуга (§8.3) копирует четыре поля группы C из predicted_next в
    реальное h; список в metadata должен совпадать с этим переносом, чтобы
    провенанс исхода был проверяем, а не декларативен.
    """
    store = _MockStore()
    controller = _MockController(action=Action.WAIT, f_t=0.7)
    medium = _make_medium(genome, controller, store)

    medium.tick(StateVector(), tick=0)

    meta = store.writes[-1]["metadata"]
    assert meta["efferent_fields"] == [
        "sigma_self",
        "sigma_user",
        "sigma_world",
        "sigma_meta",
    ]
    # Эти же поля присутствуют в сыром предсказании эвристики.
    for name in meta["efferent_fields"]:
        assert name in meta["predicted_next"]


def test_metadata_exogenous_excludes_sigma(genome):
    """exogenous_fields — только изменившиеся НЕ-эфферентные поля.

    Прошлая запись — дефолтный вектор; на входе меняется датчик
    (intero_cpu_temp), а sigma_self меняется уже внутри тика (эфферентно,
    SELF_PROBE). Экзогенным считается только датчик: sigma_* — суррогат
    эвристики, а не внешний исход.
    """
    store = _MockStore()
    store.write(
        0,
        StateVector(),
        GainVector(),
        0.7,
        Valence(0.0, ValenceLabel.NEUTRAL),
        Mode.STABILITY,
        PredictionError(),
        "medium",
    )
    controller = _MockController(action=Action.SELF_PROBE, f_t=0.7)
    medium = _make_medium(genome, controller, store)

    h_in = StateVector(intero_cpu_temp=0.4)
    medium.tick(h_in, tick=1)

    written = store.writes[-1]
    meta = written["metadata"]
    # Изменившееся поле датчика — экзогенное.
    assert "intero_cpu_temp" in meta["exogenous_fields"]
    # Эпистемические поля — эфферентный суррогат, не экзогенные.
    assert "sigma_self" not in meta["exogenous_fields"]
    assert "sigma_meta" not in meta["exogenous_fields"]
    # При этом sigma_self реально изменилась именно эфферентной дугой.
    assert written["h"].sigma_self < h_in.sigma_self


def test_layers_communicate_via_store(genome):
    """fast чистый (не пишет store), medium читает store и дописывает версию."""
    store = _MockStore()
    fast = _make_fast(genome, _MockInteroception(temperature=0.4, margin=0.9))
    medium = _make_medium(genome, _MockController(f_t=0.5), store)

    # Шаг 1: fast только считает свежий h, в журнал НЕ пишет.
    h_intero, _ = fast.tick(StateVector(), tick=0)
    assert store.writes == [], "fast не должен писать в журнал версий"

    # Шаг 2: medium читает журнал (история валентности) и дописывает версию.
    reads_before = store.read_calls
    medium.tick(h_intero, tick=1)
    assert store.read_calls > reads_before, "medium должен читать журнал"
    assert len(store.writes) == 1, "medium должен дописать ровно одну версию"
    # Свежая интероцепция от fast доехала до записанного h.
    assert store.writes[-1]["h"].intero_cpu_temp == pytest.approx(0.4)


# ----------------------------------------------------------------------
# Gating сна в medium-слое (§8.8): сон по триггерам, а не по таймеру
# ----------------------------------------------------------------------
def _seed_history(store, count=30):
    """Дописывает ``count`` medium-записей с ненулевой валентностью (для replay)."""
    for index in range(count):
        store.write(
            index,
            StateVector(),
            GainVector(),
            0.5,
            Valence(0.5, ValenceLabel.POSITIVE),
            Mode.STABILITY,
            PredictionError(),
            "medium",
        )


def test_medium_skips_sleep_below_trigger(genome):
    """sp ниже sleep_pressure_trigger → сна нет, sp только накапливается."""
    store = _MockStore()
    controller = _MockController(mode=Mode.STABILITY, f_t=0.5)
    medium = _make_medium(genome, controller, store)

    medium.tick(StateVector(sleep_pressure=0.1), tick=0)

    meta = store.writes[-1]["metadata"]
    assert meta["slept"] is False
    assert "sleep_mode" not in meta
    assert store.writes[-1]["h"].sleep_pressure >= 0.1  # накопление, не разгрузка


def test_medium_full_sleep_on_sp_threshold(genome):
    """STABILITY: sp достигает 0.55 → full sleep разгружает и пишет sleep-поля."""
    store = _MockStore()
    _seed_history(store, count=30)
    controller = _MockController(mode=Mode.STABILITY, f_t=2.5)
    medium = _make_medium(genome, controller, store)

    # 0.5499 + kappa·(1 + 2.5 + surprise) ≥ 0.55 → сон.
    medium.tick(StateVector(sleep_pressure=0.5499), tick=30)

    meta = store.writes[-1]["metadata"]
    assert meta["slept"] is True
    assert meta["sleep_mode"] == Mode.STABILITY.value
    assert meta["sleep_twitches"] >= 1
    assert meta["sleep_replayed"] == 30
    assert meta["sleep_pressure_after"] < meta["sleep_pressure_before"]
    assert store.writes[-1]["h"].sleep_pressure == pytest.approx(
        meta["sleep_pressure_after"]
    )


def test_medium_micro_sleep_on_interval(genome):
    """PROTECTION: за micro_sleep_interval_ticks срабатывает ровно один micro-sleep."""
    store = _MockStore()
    interval = int(genome.get_endogenous_params()["micro_sleep_interval_ticks"])
    controller = _MockController(mode=Mode.PROTECTION, f_t=64.0)
    medium = _make_medium(genome, controller, store)

    for index in range(interval):
        h = store.writes[-1]["h"] if store.writes else StateVector()
        medium.tick(h, tick=index)

    slept = [written for written in store.writes if written["metadata"]["slept"]]
    assert len(slept) == 1, "за один интервал должен сработать один micro-sleep"
    meta = slept[0]["metadata"]
    assert meta["sleep_mode"] == Mode.PROTECTION.value
    assert meta["sleep_twitches"] == 0
    assert meta["sleep_pressure_after"] <= 0.75


def test_slow_tick_is_noop(genome):
    """slow-слой больше не спит и не пишет: возвращает пустой отчёт."""
    store = _MockStore()
    slow = _make_slow(genome, store)

    report = slow.tick(Mode.STABILITY, tick=0)

    assert report.replayed == 0
    assert report.twitches == 0
    assert store.writes == []


# ----------------------------------------------------------------------
# Интервал fast-тика: только режим (§0.6, без arousal)
# ----------------------------------------------------------------------
def test_fast_interval_from_mode_only(genome):
    """fast_interval = база/множитель режима; PROTECTION ≈66.7, STABILITY=1000."""
    coordinator = _make_coordinator(genome, _MockStore())

    protection = coordinator.fast_interval_ms(Mode.PROTECTION)
    stability = coordinator.fast_interval_ms(Mode.STABILITY)

    assert protection == pytest.approx(200.0 / 3.0)
    assert stability == pytest.approx(200.0 / 0.2)


# ----------------------------------------------------------------------
# Слои не импортируют друг друга напрямую (AST, как test_no_bio_names)
# ----------------------------------------------------------------------
def _imported_layer_modules(tree):
    """Возвращает имена layer-модулей, импортированных в AST."""
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            last = node.module.split(".")[-1]
            if last in _LAYER_MODULES:
                found.add(last)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                last = alias.name.split(".")[-1]
                if last in _LAYER_MODULES:
                    found.add(last)
    return found


def test_no_direct_calls_between_layers():
    """fast/medium/slow не импортируют соседние слои (общение — через store)."""
    layers_dir = SRC_ROOT / "homeostatic_core" / "layers"
    violations = []
    for filename in ("fast_layer.py", "medium_layer.py", "slow_layer.py"):
        own = filename[:-3]  # например "fast_layer"
        source = (layers_dir / filename).read_text(encoding="utf-8")
        tree = ast.parse(source, filename=filename)
        imported = _imported_layer_modules(tree) - {own}
        if imported:
            violations.append(f"{filename} imports sibling layers: {sorted(imported)}")
    assert not violations, (
        "layers must not import each other directly:\n" + "\n".join(violations)
    )


# ----------------------------------------------------------------------
# Координатор: start/stop трёх daemon-потоков
# ----------------------------------------------------------------------
def test_coordinator_starts_and_stops(genome):
    """start() поднимает 3 потока, stop() их джойнит (без зависших daemon)."""
    coordinator = _make_coordinator(genome, _MockStore())
    baseline = set(threading.enumerate())
    try:
        coordinator.start()
        # Регистрация потока в threading.enumerate() идёт чуть позже start().
        deadline = time.monotonic() + 1.0
        appeared = []
        while time.monotonic() < deadline:
            appeared = [t for t in threading.enumerate() if t not in baseline]
            if len(appeared) >= 3:
                break
            time.sleep(0.005)
        assert len(appeared) == 3, f"expected 3 coordinator threads, got {len(appeared)}"
    finally:
        coordinator.stop()

    leftover = [t for t in threading.enumerate() if t not in baseline and t.is_alive()]
    assert not leftover, f"coordinator threads still alive after stop(): {leftover}"


def test_coordinator_medium_loop_calls_coreg_update(genome):
    """_medium_tick_once продвигает ко-регуляцию (coreg.update) перед medium.tick.

    Проверка синхронная (без потоков), поэтому детерминированная: без вызова
    coreg.update в автономном режиме диада была бы «заморожена» (принцип #17).
    """
    coreg = _MockCoreg()
    medium = _ThreadMedium()
    coordinator = LayerCoordinator(
        fast=cast("FastLayer", _ThreadFast()),
        medium=cast("MediumLayer", medium),
        slow=cast("SlowLayer", _ThreadSlow()),
        state_store=cast("StateStore", _MockStore()),
        genome=genome,
        gains=GainSystem(genome),
        modes=ModeSystem(genome),
        coreg=cast("CoregulationManager", coreg),
    )

    coordinator._medium_tick_once()  # одна итерация синхронно, без потоков

    assert coreg.calls == 1, "medium-цикл должен продвигать ко-регуляцию"
    assert medium.calls == 1, "medium.tick должен выполниться ровно один раз"


# ----------------------------------------------------------------------
# Внешние раздельные PE через record_prediction_errors (§8.9)
# ----------------------------------------------------------------------
def test_medium_records_external_pe(genome):
    """PE считаются с весами доверия: pe_user→trust user, pe_world→trust model."""
    store = _MockStore()
    trust = TrustScorer(genome)
    heuristic = HeuristicTransition()
    controller = RuleController(
        genome=genome,
        gains=GainSystem(genome),
        modes=ModeSystem(genome),
        coreg=CoregulationManager(),
        trust=trust,
        heuristic=heuristic,
    )
    medium = MediumLayer(
        controller=controller,
        valence=ValenceComputer(genome),
        shield=ViabilityShield(genome, heuristic=heuristic),
        endogenous=EndogenousActivity(genome, cast("StateStore", store)),
        state_store=cast("StateStore", store),
        genome=genome,
    )

    pe = medium.record_prediction_errors(
        {"user": 0.5, "world": 0.5}, 0.2, 0.7
    )

    assert pe.pe_user == pytest.approx(abs(0.5 - 0.2) * trust.get("user"))
    assert pe.pe_world == pytest.approx(abs(0.5 - 0.7) * trust.get("model"))


# ----------------------------------------------------------------------
# Восстановление состояния (рестарт: продолжение контура, §0.5)
# ----------------------------------------------------------------------
def test_coordinator_restore_tick(genome):
    """restore_tick выставляет счётчик; следующий _next_tick продолжает с +1.

    Координатор ведёт СВОЙ счётчик тиков (потоки fast/medium/slow), отдельный
    от фасадного. При рестарте он обязан продолжаться с номера последней записи,
    иначе daemon-режим писал бы tick с 1.
    """
    coordinator = _make_coordinator(genome, _MockStore())

    coordinator.restore_tick(42)

    assert coordinator._tick == 42
    assert coordinator._next_tick() == 43


def test_medium_restore_pe(genome):
    """restore_pe переносит PE-каналы в следующую запись (PE не обнуляется).

    Без восстановления первая medium-запись после рестарта унесла бы (0,0),
    хотя pe_user/pe_world персистентны в V001 (§0.8).
    """
    store = _MockStore()
    medium = _make_medium(genome, _MockController(f_t=0.5), store)

    medium.restore_pe(PredictionError(pe_user=0.25, pe_world=0.75))
    medium.tick(StateVector(), tick=0)

    written = store.writes[-1]
    assert written["pe"].pe_user == pytest.approx(0.25)
    assert written["pe"].pe_world == pytest.approx(0.75)







