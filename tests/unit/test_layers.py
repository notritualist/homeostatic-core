"""
tests/unit/test_layers.py

Unit tests for the Phase 0.10b layers and coordinator, DB-free.

Eleven tests cover the §0.6 tick split: the fast layer writes only intero and
viability_margin and does NOT touch medium fields (F_t/valence/gains/
sleep_pressure) nor flood the store; the medium layer appends F_t/valence/gains/
sleep_pressure (accumulation) and PE (never None) and records external PE only
via record_prediction_errors; the layers communicate through the store (fast is
pure, medium reads+writes); PROTECTION dispatches micro-sleep while STABILITY
runs full sleep; the slow layer relieves sleep_pressure with n_replayed>0; the
fast interval depends on the mode only; layers do not import each other (AST);
external PE is weighted by trust; and the coordinator starts/stops three daemon
threads cleanly. The StateStore is replaced by a duck-typed mock (as in 0.10a).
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


class _MockEndogenous:
    """Мок EndogenousActivity: фиксирует аргументы update_sleep_pressure."""

    def __init__(self, replayed=20):
        self._replayed = replayed
        self.n_replayed = None
        self.sp_before = None
        self.f_t = None
        self.s_t = None
        self.sleep_modes = []

    def sleep_cycle(self, mode):
        self.sleep_modes.append(mode)
        return SleepReport(mode=mode, replayed=self._replayed)

    def update_sleep_pressure(self, sp, f_t, s_t, n_replayed):
        self.sp_before = sp
        self.f_t = f_t
        self.s_t = s_t
        self.n_replayed = n_replayed
        return sp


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
# Slow-слой (§0.6: сон + разгрузка sleep_pressure)
# ----------------------------------------------------------------------
def test_protection_uses_micro_schedule(genome):
    """slow.tick(PROTECTION) идёт в micro-sleep: режим PROTECTION, twitches=0."""
    store = _MockStore()
    slow = _make_slow(genome, store)

    report = slow.tick(Mode.PROTECTION, tick=0)

    assert report.mode == Mode.PROTECTION
    assert report.twitches == 0


def test_stability_uses_full_sleep(genome):
    """slow.tick(STABILITY) идёт в full sleep: режим STABILITY, twitches≥1."""
    store = _MockStore()
    slow = _make_slow(genome, store)

    report = slow.tick(Mode.STABILITY, tick=0)

    assert report.mode == Mode.STABILITY
    assert report.twitches >= 1


def test_slow_calls_update_sleep_pressure_with_replayed(genome):
    """slow передаёт n_replayed = report.replayed (>0) — это РАЗГРУЗКА, не 0."""
    store = _MockStore()
    endogenous = _MockEndogenous(replayed=20)
    slow = _make_slow(genome, store, endogenous=endogenous)

    report = slow.tick(Mode.STABILITY, tick=0)

    assert report.replayed == 20
    assert endogenous.n_replayed == 20       # именно report.replayed, а не 0
    assert endogenous.sp_before is not None  # sp прочитан из состояния
    # sleep_pressure_before/after заполнены в отчёте.
    assert report.sleep_pressure_before == pytest.approx(endogenous.sp_before)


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







