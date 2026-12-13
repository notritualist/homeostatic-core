"""
tests/unit/test_genome_params_effective.py

Mutation guard: every Phase-0 scalar genome leaf must have a runtime effect.

Mirrors the traversal of ``test_genome_params_consumed.py`` (same
``PARAMETER_SECTIONS`` / ``_iter_scalar_leaves``) but checks the OPPOSITE
property: instead of "is the leaf read as a string literal", it asks "does a
±20% change of the leaf change the behaviour of a fixed scenario". This catches
parameters that are read but inert (e.g. b2 is read but multiplied by r_policy=0).

For each numeric Phase-0 scalar leaf the test builds a temporary genome (±20%,
linked leaves perturbed together), runs a fixed set of deterministic scenarios
through the real loop, and compares a metric vector against the baseline. A
parameter is "alive" if at least one scenario/metric changes. Known class-A
wiring debt lives in ``tests/known_inert.py`` and is xfailed strictly; if the
code is later wired, the xfail flips to XPASS -> FAIL (debt guard).

``tier_1.layers.*`` is excluded here: those are scheduler intervals consumed only
by the daemon coordinator and are covered by a direct test
(``test_layer_params_drive_fast_interval``).

Scenarios (cheap first, early exit on the first detectable effect; each genome
leaf uses its section's subset, plus a few per-leaf overrides):
  healthy            — mock "all zeros" + observations (incl. source="internet"/model);
  forced_protection  — soft threat (intero=0.9, margin=0.5), no Tier-0 violation;
  real_manager       — real InteroceptionManager + SubstrateSimulator (viability);
  budget_seeded      — seeded budget_margin=0.19 (budget panic / shield);
  pre_sleep_full     — history + seeded sleep_pressure=0.55 (full sleep path);
  pre_sleep_relief   — seeded sleep_pressure=0.85 (sleep_pressure relief display);
  pre_sleep_micro    — Tier-0 danger + seeded sleep_pressure=0.64 (micro sleep);
  pre_sleep_interval — Tier-0 danger, ~510 ticks (interval micro-sleep path);
  separation         — caregiver with no contact (separation/affiliation);
  varying            — time-varying margin/intero (smooth Δmargin for §5 params).
"""

import copy
import random
from collections import Counter
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Optional, cast

import pytest
import yaml

import homeostatic_core
from homeostatic_core import HomeostaticCore
from homeostatic_core.errors import ConfigError
from homeostatic_core.types import (
    GainVector,
    Mode,
    PredictionError,
    StateVector,
    Valence,
    ValenceLabel,
)

from ..known_inert import KNOWN_INERT

# tests/unit/test_genome_params_effective.py -> корень репозитория -> src/
SRC_ROOT = Path(__file__).resolve().parents[2] / "src"
GENOME_PATH = SRC_ROOT / "homeostatic_core" / "configs" / "genome.yaml"

# Текущая фаза проекта (как в test_genome_params_consumed.py).
CURRENT_PHASE = 0

# Тот же обход, что в test_genome_params_consumed, КРОМЕ tier_1.layers:
# интервалы слоёв потребляются только демоном-координатором и покрыты
# отдельным прямым тестом test_layer_params_drive_fast_interval.
PARAMETER_SECTIONS = (
    ("tier_1", "gain_coefficients"),
    ("tier_1", "viability"),
    ("tier_1", "valence"),
    ("tier_1", "modes"),
    ("tier_1", "controller"),
    ("tier_1", "trust"),
    ("tier_1", "endogenous"),
    ("tier_1", "yoked"),
    ("tier_1", "fallback"),
    ("tier_1", "prediction_error"),
    ("ontogeny", "internalization"),
    ("ontogeny", "llm_gate"),
)

# «Связанные» листья, которые обязаны возмущаться вместе, иначе ломается
# валидация генома (threat_knee обязан равняться viability.knee, §8.7).
_LINKED: dict[str, str] = {
    "tier_1.gain_coefficients.threat_gain.threat_knee": "tier_1.viability.knee",
    "tier_1.viability.knee": "tier_1.gain_coefficients.threat_gain.threat_knee",
    # Порядок sleep-триггеров валидируется (full < micro): возмущаем парой,
    # иначе +20% к любому из них ломает валидацию и направление пропускается.
    "tier_1.endogenous.sleep_pressure_trigger": "tier_1.endogenous.micro_sleep_pressure_trigger",
    "tier_1.endogenous.micro_sleep_pressure_trigger": "tier_1.endogenous.sleep_pressure_trigger",
}

# Порядок сценариев «от дешёвых к дорогим». Для каждого префикса секции
# можно ограничить набор (см. _SECTION_SCENARIOS), чтобы не гонять 600-тиковые
# сценарии там, где они физически не могут ничего изменить.
_SEED = 20261213
_PARAM_FACTORS = (1.2, 0.8)  # ±20%

_SECTION_SCENARIOS: dict[str, tuple[str, ...]] = {
    "tier_1.gain_coefficients": ("healthy", "forced_protection", "varying"),
    "tier_1.viability": ("healthy", "forced_protection", "real_manager"),
    "tier_1.valence": ("healthy", "varying"),
    "tier_1.modes": ("healthy", "forced_protection", "separation"),
    "tier_1.controller": ("healthy", "forced_protection", "separation"),
    "tier_1.trust": ("healthy",),
    "tier_1.endogenous": (
        "healthy", "forced_protection",
        "pre_sleep_full", "pre_sleep_micro", "pre_sleep_interval",
    ),
    "tier_1.fallback": ("healthy", "budget_seeded"),
    "tier_1.prediction_error": ("healthy",),
    "ontogeny.internalization": ("healthy",),
}

# Отдельные листья, которым нужен ДОПОЛНИТЕЛЬНЫЙ сценарий сверх секционного
# набора (f1/affiliation проявляется только при separation>0).
_LEAF_EXTRA_SCENARIOS: dict[str, tuple[str, ...]] = {
    "tier_1.gain_coefficients.affiliation_gain.f1": ("separation",),
    # e3 — вклад сепарации в тоническую защиту (e3·sep·(1-g6)): нужен sep>0.
    "tier_1.gain_coefficients.threat_gain.e3": ("separation",),
}

# Для «дорогих» sleep-листьев — точечный сценарий вместо всего набора §8.8
# (каждый параметр питает конкретную суб-формулу; гонять 5 сценариев незачем).
_LEAF_OVERRIDE_SCENARIOS: dict[str, tuple[str, ...]] = {
    "tier_1.endogenous.kappa_accum": ("healthy", "forced_protection"),
    "tier_1.endogenous.f_saturation": ("forced_protection",),
    "tier_1.endogenous.replay_batch": ("pre_sleep_full",),
    "tier_1.endogenous.twitch_base": ("pre_sleep_full",),
    "tier_1.endogenous.sleep_pressure_trigger": ("pre_sleep_full",),
    "tier_1.endogenous.kappa_relief_per_episode": ("pre_sleep_relief",),
    "tier_1.endogenous.micro_sleep_batch": ("pre_sleep_micro",),
    "tier_1.endogenous.micro_sleep_pressure_trigger": ("pre_sleep_micro",),
    "tier_1.endogenous.micro_sleep_interval_ticks": ("pre_sleep_interval",),
    "tier_1.endogenous.micro_sleep_force_delta": ("pre_sleep_interval",),
    # initial_internet: в сценарии «healthy» ошибки интернета крупные, поэтому
    # trust["internet"] сходится к theta_min и стартовое значение невидимо.
    # Изолируем вес: одно интернет-наблюдение (предсказание ещё пустое → вес не
    # обновляется) масштабирует PE_world на всём прогоне (medium в tick PE не
    # пересчитывает). Без source-фикса PE_world брался бы по trust["model"].
    "tier_1.trust.initial_internet": ("trust_internet",),
}


# ----------------------------------------------------------------------
# Обход листьев генома (тот же рекурсивный обход, что в consumed-тесте)
# ----------------------------------------------------------------------
def _iter_scalar_leaves(node: Any, prefix: str) -> list[tuple[str, str]]:
    """Возвращает [(полный_путь, имя_листа)] для не-словарных значений.

    Списки/строки/bool тоже попадают сюда как листья — фильтр по числовому
    типу делается уже на уровне сборки ``_LEAVES`` (params-тест возмущает
    только скалярные ЧИСЛА).
    """
    leaves: list[tuple[str, str]] = []
    if not isinstance(node, dict):
        return leaves
    for key, value in node.items():
        path = f"{prefix}.{key}"
        if isinstance(value, dict):
            leaves.extend(_iter_scalar_leaves(value, path))
        else:
            leaves.append((path, str(key)))
    return leaves


def _get_leaf(genome: dict[str, Any], path: str) -> Any:
    """Возвращает значение листа по точечному пути."""
    node: Any = genome
    for part in path.split("."):
        node = node[part]
    return node


def _set_leaf(genome: dict[str, Any], path: str, value: float) -> None:
    """Записывает значение в лист по точечному пути (mutates ``genome``)."""
    parts = path.split(".")
    node: Any = genome
    for part in parts[:-1]:
        node = node[part]
    node[parts[-1]] = value


def _load_default_genome() -> tuple[dict[str, Any], list[tuple[str, float]]]:
    """Загружает геном и собирает Phase-0 числовые скалярные листья.

    Возвращает (genome_dict, [(path, value)]). Списочные/строковые/bool
    листья и всё, что помечено ``phase_gate > CURRENT_PHASE``, отбрасываются.
    """
    with GENOME_PATH.open("r", encoding="utf-8") as stream:
        genome = yaml.safe_load(stream)
    tier_1 = genome.get("tier_1") or {}
    gate = {
        str(path): int(phase)
        for path, phase in (tier_1.get("phase_gate") or {}).items()
    }
    leaves: list[tuple[str, float]] = []
    for section_root, section_name in PARAMETER_SECTIONS:
        root = genome.get(section_root)
        if not isinstance(root, dict):
            continue
        section = root.get(section_name)
        if section is None:
            continue
        for path, _leaf in _iter_scalar_leaves(
            section, f"{section_root}.{section_name}"
        ):
            if gate.get(path, 0) > CURRENT_PHASE:
                continue
            value = _get_leaf(genome, path)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                continue
            leaves.append((path, float(value)))
    return genome, leaves


_GENOME, _LEAVES = _load_default_genome()
_LEAF_VALUE: dict[str, float] = dict(_LEAVES)

# Кэш разобранных конфигов: сборка ядра на 77% состоит из парсинга YAML
# (genome + interoception + coregulation). Разбираем один раз C-парсером и
# подсовываем в реестры через monkeypatch ниже — это главный рычаг бюджета.
from homeostatic_core.coregulation import DEFAULT_CONFIG_PATH as _COREG_CFG_PATH  # noqa: E402
from homeostatic_core.interoception.manager import DEFAULT_CONFIG_PATH as _INTERO_CFG_PATH  # noqa: E402


def _fast_config(path: Any) -> dict[str, Any]:
    """Разбирает YAML быстрым C-парсером (libyaml)."""
    with open(path, "r", encoding="utf-8") as stream:
        return yaml.load(stream, Loader=yaml.CSafeLoader) or {}


_INTERO_CONFIG = _fast_config(_INTERO_CFG_PATH)
_COREG_CONFIG = _fast_config(_COREG_CFG_PATH)
# «Следующий геном» для сборки: None -> дефолтный, иначе возмущённый dict.
_LOADER: dict[str, Any] = {"genome": None}


def _scenarios_for(path: str) -> tuple[str, ...]:
    """Выбирает сценарии для листа: точечный override, иначе секция + дополнения."""
    override = _LEAF_OVERRIDE_SCENARIOS.get(path)
    if override is not None:
        return override
    section = ".".join(path.split(".")[:2])
    ordered = list(_SECTION_SCENARIOS.get(section, ("healthy",)))
    for extra in _LEAF_EXTRA_SCENARIOS.get(path, ()):
        if extra not in ordered:
            ordered.append(extra)
    return tuple(ordered)


def _perturbed_genome(path: str, factor: float) -> Optional[dict[str, Any]]:
    """Строит копию генома с ±20% к листу (связанные листья — вместе).

    Значение берётся из базового ``_GENOME``, чтобы связанные листья
    возмущались от своей собственной базы. Возвращает None, если лист не
    числовой.
    """
    data = copy.deepcopy(_GENOME)
    targets = {path}
    linked = _LINKED.get(path)
    if linked is not None:
        targets.add(linked)
    for target in targets:
        base = _get_leaf(data, target)
        if isinstance(base, bool) or not isinstance(base, (int, float)):
            return None
        _set_leaf(data, target, float(base) * factor)
    return data



# ----------------------------------------------------------------------
# Вектор метрик трассы и сравнение
# ----------------------------------------------------------------------
@dataclass
class _Metrics:
    """Снимок поведения прогона для сравнения baseline vs perturbation.

    Распределения (действия/режимы/метки валентности) сравниваются
    TV-расстоянием; скаляры — абсолютной разницей.
    """

    action_counts: dict[str, int]
    mode_counts: dict[str, int]
    valence_counts: dict[str, int]
    final_f: float
    final_sp: float
    max_threat: float
    dream_count: int
    conf_sum: float
    sleep_replayed_sum: int
    sleep_twitches_sum: int
    sleep_sp_after_last: float
    final_pe_user: float
    final_pe_world: float
    final_cal_user: float
    final_cal_world: float
    final_internalization: float
    mean_abs_valence: float
    mean_f: float
    mean_sp: float
    # Скорость сходимости kappa (её растит/замедляет g3-удвоение §4.3) — фиксируем
    # средним, иначе транзиент на поле-в-полосе невидим для финальных метрик.
    mean_kappa_calibration: float


def _tv(a: dict[str, int], b: dict[str, int]) -> float:
    """Полное вариационное расстояние между двумя счетчиками."""
    keys = set(a) | set(b)
    ta = sum(a.values()) or 1
    tb = sum(b.values()) or 1
    return 0.5 * sum(abs(a.get(k, 0) / ta - b.get(k, 0) / tb) for k in keys)


def _differs(a: _Metrics, b: _Metrics, eps: float = 1e-12) -> bool:
    """True, если трассы различимы хотя бы по одной метрике.

    Прогон детерминирован (random.seed фиксирован, сценарий фиксирован),
    поэтому по-настоящему неиспользуемый параметр даёт бит-в-бит идентичную
    трассу (все разницы ровно 0). Eps защищает от теоретического дрейфа
    плавающей точки.
    """
    return (
        _tv(a.action_counts, b.action_counts) > eps
        or _tv(a.mode_counts, b.mode_counts) > eps
        or _tv(a.valence_counts, b.valence_counts) > eps
        or abs(a.final_f - b.final_f) > eps
        or abs(a.final_sp - b.final_sp) > eps
        or abs(a.max_threat - b.max_threat) > eps
        or a.dream_count != b.dream_count
        or abs(a.conf_sum - b.conf_sum) > eps
        or a.sleep_replayed_sum != b.sleep_replayed_sum
        or a.sleep_twitches_sum != b.sleep_twitches_sum
        or abs(a.sleep_sp_after_last - b.sleep_sp_after_last) > eps
        or abs(a.final_pe_user - b.final_pe_user) > eps
        or abs(a.final_pe_world - b.final_pe_world) > eps
        or abs(a.final_cal_user - b.final_cal_user) > eps
        or abs(a.final_cal_world - b.final_cal_world) > eps
        or abs(a.final_internalization - b.final_internalization) > eps
        or abs(a.mean_abs_valence - b.mean_abs_valence) > eps
        or abs(a.mean_f - b.mean_f) > eps
        or abs(a.mean_sp - b.mean_sp) > eps
        or abs(a.mean_kappa_calibration - b.mean_kappa_calibration) > eps
    )


def _collect(core: HomeostaticCore, actions: list[Any]) -> _Metrics:
    """Собирает метрики из возвращённых действий и append-only истории."""
    records = list(reversed(core._state_store.history(limit=10**7)))
    ticks = [r for r in records if (r.metadata or {}).get("action")]
    if not ticks:
        # На всякий случай: пустая трасса (сценарий без тиков).
        return _Metrics(
            action_counts={}, mode_counts={}, valence_counts={},
            final_f=0.0, final_sp=0.0, max_threat=0.0, dream_count=0, conf_sum=0.0,
            sleep_replayed_sum=0, sleep_twitches_sum=0, sleep_sp_after_last=0.0,
            final_pe_user=0.0, final_pe_world=0.0, final_cal_user=0.0,
            final_cal_world=0.0, final_internalization=0.0, mean_abs_valence=0.0,
            mean_f=0.0, mean_sp=0.0, mean_kappa_calibration=0.0,
        )
    final = ticks[-1]
    slept = [r for r in ticks if (r.metadata or {}).get("slept")]
    pe = final.pe
    cal = core.get_calibration_errors()
    n = len(ticks)
    return _Metrics(
        action_counts=dict(Counter(a.action_type.value for a in actions)),
        mode_counts=dict(Counter(r.mode.value for r in ticks)),
        valence_counts=dict(Counter(r.valence.label.value for r in ticks)),
        final_f=float(final.F_t),
        final_sp=float(final.h.sleep_pressure),
        max_threat=max(float(r.g.threat_gain) for r in ticks),
        dream_count=len(slept),
        conf_sum=sum(float(a.confidence) for a in actions),
        sleep_replayed_sum=sum(
            int((r.metadata or {}).get("sleep_replayed", 0)) for r in ticks
        ),
        sleep_twitches_sum=sum(
            int((r.metadata or {}).get("sleep_twitches", 0)) for r in ticks
        ),
        sleep_sp_after_last=(
            float((slept[-1].metadata or {}).get("sleep_pressure_after", final.h.sleep_pressure))
            if slept
            else float(final.h.sleep_pressure)
        ),
        final_pe_user=float(pe.pe_user),
        final_pe_world=float(pe.pe_world),
        final_cal_user=float(cal["pe_user"]),
        final_cal_world=float(cal["pe_world"]),
        final_internalization=float(final.h.coreg_internalization),
        mean_abs_valence=sum(abs(float(r.valence.scalar)) for r in ticks) / n,
        mean_f=sum(float(r.F_t) for r in ticks) / n,
        mean_sp=sum(float(r.h.sleep_pressure) for r in ticks) / n,
        mean_kappa_calibration=sum(float(r.h.kappa_calibration) for r in ticks) / n,
    )



# ----------------------------------------------------------------------
# Сценарии: детерминированная интероцепция, посев состояния, прогоны
# ----------------------------------------------------------------------
class _MockIntero:
    """Duck-typed InteroceptionManager: apply() возвращает заданные overrides."""

    def __init__(self, **overrides: float) -> None:
        self._overrides = overrides

    def apply(self, h: StateVector, tick: int = 0) -> StateVector:
        return replace(h, **self._overrides)


def _inject_mock(core: HomeostaticCore, **overrides: float) -> None:
    """Подменяет интероцепцию моком (щит/контроллер остаются реальными)."""
    # cast(Any, ...): _MockIntero — duck-typed замена InteroceptionManager по
    # контракту apply(h, tick), как и в tests/integration/test_phase0_diad.py.
    core._fast._interoception = cast(Any, _MockIntero(**overrides))


def _inject_real_manager(core: HomeostaticCore, scenario: str) -> None:
    """Ставит настоящий InteroceptionManager на драйверах SubstrateSimulator.

    Нужен, чтобы оживить viability.knee/danger_norm: мок обходит формулу
    margin §8.7, а реальный менеджер считает её из knee/danger_norm и
    нормализованных показаний симулятора.
    """
    from homeostatic_core.debug.substrate_simulator import SubstrateSimulator
    from homeostatic_core.interoception.manager import (
        DEFAULT_CONFIG_PATH as INTERO_CONFIG,
    )
    from homeostatic_core.interoception.manager import InteroceptionManager

    viability = core._genome.get_viability_params()
    core._fast._interoception = InteroceptionManager(
        INTERO_CONFIG,
        knee=float(viability["knee"]),
        danger_norm=float(viability["danger_norm"]),
        drivers=SubstrateSimulator(scenario).drivers(),
        time_fn=lambda: 0.0,
    )


def _seed_state(
    core: HomeostaticCore,
    *,
    sleep_pressure: Optional[float] = None,
    budget_margin: Optional[float] = None,
) -> None:
    """Дописывает начальную medium-версию с заданными sp/budget.

    medium-слой продолжает sleep_pressure/budget_margin из последней записи,
    поэтому посев этих полей позволяет сразу попасть в нужный режим
    (предсон по давлению, бюджетная паника, сепарация и т.п.).
    """
    updates: dict[str, float] = {}
    if sleep_pressure is not None:
        updates["sleep_pressure"] = float(sleep_pressure)
    if budget_margin is not None:
        updates["budget_margin"] = float(budget_margin)
    h = replace(core.get_state(), **updates)
    core._state_store.write(
        0,
        h,
        GainVector(),
        0.0,
        Valence(0.0, ValenceLabel.NEUTRAL),
        Mode.STABILITY,
        PredictionError(),
        "medium",
        metadata={"seed": True},
    )


def _observations(core: HomeostaticCore) -> None:
    """Внешние наблюдения по каналам user/internet/model (внешний референт).

    Канал model получает пару с МАЛОЙ ошибкой (0.50→0.53): это единственный
    способ оживить `pe_epsilon` — при крупной ошибке (0.1→0.9) согласие равно
    0 при любом epsilon, и параметр выглядит инертным.
    """
    core.observe(0.1, "user", "factual")
    core.observe(0.9, "user", "factual")
    core.observe(0.2, "internet", "factual")
    core.observe(0.8, "internet", "factual")
    core.observe(0.50, "model", "factual")
    core.observe(0.53, "model", "factual")



def _scenario_healthy(core: HomeostaticCore, ticks: int = 180) -> _Metrics:
    """Здоровый субстрат + наблюдения (включая source="internet")."""
    _inject_mock(core)
    actions = []
    for i in range(ticks):
        _observations(core)
        actions.append(core.tick(now_ts=1000.0 + i))
    return _collect(core, actions)


def _scenario_forced_protection(core: HomeostaticCore, ticks: int = 180) -> _Metrics:
    """Мягкая угроза (intero=0.9, margin=0.5): PROTECTION по threat, без Tier-0."""
    _inject_mock(core, intero_cpu_temp=0.9, viability_margin=0.5)
    actions = [core.tick(now_ts=1000.0 + i) for i in range(ticks)]
    return _collect(core, actions)


def _scenario_real_manager(core: HomeostaticCore, ticks: int = 90) -> _Metrics:
    """Настоящий InteroceptionManager + SubstrateSimulator (viability margin)."""
    _inject_real_manager(core, "high_load_below_knee")
    actions = [core.tick(now_ts=1000.0 + i) for i in range(ticks)]
    return _collect(core, actions)


def _scenario_budget_seeded(core: HomeostaticCore, ticks: int = 100) -> _Metrics:
    """Посев budget_margin=0.19 (ниже паники): щит режет дорогие действия."""
    _inject_mock(core)
    _seed_state(core, budget_margin=0.19)
    actions = []
    for i in range(ticks):
        _observations(core)
        actions.append(core.tick(now_ts=1000.0 + i))
    return _collect(core, actions)


def _scenario_pre_sleep_full(core: HomeostaticCore, ticks: int = 150) -> _Metrics:
    """Посев sp=0.54 после накопления истории: full sleep по триггеру §8.8.

    Сначала прогоняем 160 тиков, чтобы в журнале было >replay_batch записей
    (иначе full sleep срабатывает на почти пустой истории и replay_batch/число
    replay не наблюдаемо), затем поднимаем sp до 0.54 и добираем тики до сна.
    """
    _inject_mock(core)
    actions = [core.tick(now_ts=1000.0 + i) for i in range(130)]
    _seed_state(core, sleep_pressure=0.55)
    actions += [core.tick(now_ts=1130.0 + i) for i in range(ticks - 130)]
    return _collect(core, actions)


def _scenario_pre_sleep_relief(core: HomeostaticCore, ticks: int = 60) -> _Metrics:
    """Посев sp=0.85 после короткой истории: full sleep и разгрузка §8.8.

    Высокий sp нужен, чтобы разгрузка ``kappa_relief_per_episode·n_replayed``
    НЕ клипалась в 0 (иначе ±20% relief неразличимы). Короткая история —
    чтобы число replay было мало и вклад relief в sp_after был виден.
    """
    _inject_mock(core)
    actions = [core.tick(now_ts=1000.0 + i) for i in range(20)]
    _seed_state(core, sleep_pressure=0.85)
    actions += [core.tick(now_ts=1020.0 + i) for i in range(ticks - 20)]
    return _collect(core, actions)


def _scenario_pre_sleep_micro(core: HomeostaticCore, ticks: int = 100) -> _Metrics:
    """Tier-0 danger + посев sp=0.64: micro-sleep по абсолютному порогу."""
    _inject_mock(core, intero_cpu_temp=1.0, viability_margin=0.0)
    _seed_state(core, sleep_pressure=0.64)
    actions = [core.tick(now_ts=1000.0 + i) for i in range(ticks)]
    return _collect(core, actions)


def _scenario_pre_sleep_interval(core: HomeostaticCore, ticks: int = 505) -> _Metrics:
    """Tier-0 danger, 505 тиков: micro-sleep по интервалу + накоплению (§8.8)."""
    _inject_mock(core, intero_cpu_temp=1.0, viability_margin=0.0)
    actions = [core.tick(now_ts=1000.0 + i) for i in range(ticks)]
    return _collect(core, actions)


def _scenario_separation(core: HomeostaticCore, ticks: int = 145) -> _Metrics:
    """Caregiver без контакта: separation растёт → protected + repair (§6, §0.8)."""
    _inject_mock(core)
    core.register_caregiver("cg", reliability=0.8)
    actions = [core.tick(now_ts=1000.0 + i) for i in range(ticks)]
    return _collect(core, actions)


def _scenario_trust_internet(core: HomeostaticCore, ticks: int = 60) -> _Metrics:
    """Изолирует начальный вес интернет-канала (§8.5, §8.9).

    Одно наблюдение из интернета с крупной ошибкой при ещё пустом предсказании
    (``_last_prediction["internet"]`` = None) НЕ обновляет вес доверия, поэтому
    ``trust["internet"]`` остаётся равным ``initial_internet``. Дальше цикл идёт
    без новых интернет-наблюдений, и medium-слой пишет один и тот же PE_world =
    ошибка · trust["internet"] (в tick PE не пересчитывается). Значит финальный
    ``pe_world`` (и EMA калибровки) прямо масштабируются ``initial_internet`` —
    так параметр становится наблюдаемым. Без source-фикса PE_world брался бы по
    ``trust["model"]``, и initial_internet был бы невидим.
    """
    _inject_mock(core)
    core.observe(0.9, "internet", "factual")
    actions = [core.tick(now_ts=1000.0 + i) for i in range(ticks)]
    return _collect(core, actions)


class _VaryingIntero:
    """Время-зависимая интероцепция: плавный «пилообразный» margin.

    Нужна, чтобы оживить `kappa_M`/`lambda_V`: они умножают tanh(Δmargin), а при
    НЕПОДВИЖНОМ margin Δmargin=0 и они физически не могут повлиять на трассу.
    Рампа с малым шагом (0.005/тик) держит Δmargin малым, чтобы tanh НЕ
    насыщался — иначе разница ±20% клипается в один и тот же [-1,1] и параметр
    выглядит инертным.
    """

    def apply(self, h: StateVector, tick: int = 0) -> StateVector:
        phase = int(tick) % 60
        margin = 0.7 + 0.3 * (phase / 60.0)
        return replace(h, intero_cpu_temp=0.4, viability_margin=margin)


def _scenario_varying(core: HomeostaticCore, ticks: int = 100) -> _Metrics:
    """Колеблющийся субстрат: time-varying margin/intero (оживляет §5-параметры)."""
    core._fast._interoception = cast(Any, _VaryingIntero())
    actions = [core.tick(now_ts=1000.0 + i) for i in range(ticks)]
    return _collect(core, actions)


_SCENARIOS = {
    "healthy": _scenario_healthy,
    "forced_protection": _scenario_forced_protection,
    "real_manager": _scenario_real_manager,
    "budget_seeded": _scenario_budget_seeded,
    "pre_sleep_full": _scenario_pre_sleep_full,
    "pre_sleep_relief": _scenario_pre_sleep_relief,
    "pre_sleep_micro": _scenario_pre_sleep_micro,
    "pre_sleep_interval": _scenario_pre_sleep_interval,
    "separation": _scenario_separation,
    "varying": _scenario_varying,
    "trust_internet": _scenario_trust_internet,
}



# ----------------------------------------------------------------------
# Сборка ядра, прогон и проверка действенности параметра
# ----------------------------------------------------------------------
def _build_core(genome: Optional[dict[str, Any]], tmp_path: Optional[Path]) -> HomeostaticCore:
    """Собирает фасад с заданным геномом (без записи temp-файлов).

    Геном внедряется напрямую через monkeypatch загрузчика реестра (см.
    autouse-фикстуру), поэтому ``tmp_path`` оставлен только для совместимости
    сигнатуры и не используется.
    """
    _LOADER["genome"] = genome
    try:
        return HomeostaticCore(prod_mode=False)
    finally:
        _LOADER["genome"] = None


def _measure(
    genome: Optional[dict[str, Any]], scenario_name: str, tmp_path: Optional[Path]
) -> _Metrics:
    """Собирает ядро под геном, фиксирует seed и прогоняет сценарий."""
    core = _build_core(genome, tmp_path)
    random.seed(_SEED)
    return _SCENARIOS[scenario_name](core)


_BASELINE_CACHE: dict[str, _Metrics] = {}


def _baseline(scenario_name: str) -> _Metrics:
    """Baseline-метрики сценария на дефолтном геноме (кэш на процесс)."""
    if scenario_name not in _BASELINE_CACHE:
        _BASELINE_CACHE[scenario_name] = _measure(None, scenario_name, None)
    return _BASELINE_CACHE[scenario_name]


def _param_is_effective(path: str, tmp_path: Path) -> bool:
    """True, если ±20% к листу меняет трассу хотя бы в одном сценарии.

    Невалидное направление (ломает кросс-полевую валидацию генома, напр.
    порядок sleep-триггеров) пропускается — это ограничение генома, а не
    инертность параметра.
    """
    for scenario_name in _scenarios_for(path):
        base = _baseline(scenario_name)
        for factor in _PARAM_FACTORS:
            variant = _perturbed_genome(path, factor)
            if variant is None:
                continue
            try:
                variant_metrics = _measure(variant, scenario_name, tmp_path)
            except ConfigError:
                continue  # возмущение нарушает валидацию — направление пропущено
            if _differs(variant_metrics, base):
                return True
    return False



# ----------------------------------------------------------------------
# Параметризация: класс-A инертные листья помечаются xfail(strict=True)
# ----------------------------------------------------------------------
@pytest.fixture(autouse=True)
def _fast_config_loading(monkeypatch: pytest.MonkeyPatch) -> None:
    """Внедряет кэшированные конфиги и пустые драйверы вместо парсинга YAML.

    - геном: ``GenomeRegistry.load_yaml`` читает ``_LOADER["genome"]`` (или
      дефолтный разбор), без обращения к файлу;
    - конфиги интероцепции/ко-регуляции возвращаются из кэша;
    - реальные драйверы датчиков не строятся (интероцепция подменяется моком).

    Это ускоряет сборку ядра в разы (парсинг YAML был ~77% времени сборки) и
    укладывает прогон в бюджет времени.
    """
    from homeostatic_core import coregulation as _coreg_mod
    from homeostatic_core.errors import ReadOnlyError
    from homeostatic_core.genome_registry import GenomeRegistry
    from homeostatic_core.interoception.manager import InteroceptionManager

    def fast_load_yaml(self: GenomeRegistry, path: Any = None) -> None:
        if self._loaded:
            raise ReadOnlyError(
                "genome registry is already loaded: instance is read-only"
            )
        chosen = _LOADER["genome"]
        self._data = copy.deepcopy(_GENOME if chosen is None else chosen)
        self._loaded = True

    monkeypatch.setattr(GenomeRegistry, "load_yaml", fast_load_yaml)
    monkeypatch.setattr(
        InteroceptionManager, "_load_yaml", staticmethod(lambda path: _INTERO_CONFIG)
    )
    monkeypatch.setattr(_coreg_mod, "_load_yaml", lambda path: _COREG_CONFIG)
    monkeypatch.setattr(
        homeostatic_core, "_build_interoception_drivers", lambda db: {}
    )


def _make_params() -> list[Any]:
    """Собирает pytest.param для каждого Phase-0 числового листа.

    Для пунктов из ``KNOWN_INERT`` навешивает xfail(strict=True): пока проводка
    не починена — XFAIL (ожидаемо), а если починят — XPASS -> FAIL (надо убрать
    запись из реестра).
    """
    params: list[Any] = []
    for path, _value in _LEAVES:
        if path in KNOWN_INERT:
            cls, reason = KNOWN_INERT[path]
            params.append(
                pytest.param(
                    path,
                    id=path,
                    marks=pytest.mark.xfail(reason=f"class {cls}: {reason}", strict=True),
                )
            )
        else:
            params.append(pytest.param(path, id=path))
    return params


@pytest.mark.parametrize("param_path", _make_params())
def test_phase0_scalar_param_is_effective(param_path: str, tmp_path: Path) -> None:
    """Phase-0 скалярный параметр меняет поведение хотя бы в одном сценарии."""
    assert _param_is_effective(param_path, tmp_path), (
        f"Phase-0 genome parameter {param_path!r} is consumed but has no runtime "
        f"effect in any scenario. Either wire it (§4.3), extend a scenario, "
        f"or record it in tests/known_inert.py with a triage class."
    )


def test_known_inert_paths_are_real_phase0_leaves() -> None:
    """Каждый путь в KNOWN_INERT существует как Phase-0 числовой лист.

    Защита от опечатки: путь-«призрак» в реестре никогда не совпадёт с
    параметризованным item, и запись молча перестала бы защищать.
    """
    real = {path for path, _value in _LEAVES}
    ghost = sorted(path for path in KNOWN_INERT if path not in real)
    assert not ghost, (
        "tests/known_inert.py references non-existent / non-Phase-0 leaves: "
        + ", ".join(ghost)
    )


# ----------------------------------------------------------------------
# layers.* — прямой тест (интервалы потребляет только LayerCoordinator)
# ----------------------------------------------------------------------
def _coordinator_with_layer(tmp_path: Path, leaf: str, value: float) -> Any:
    """Собирает ядро с изменённым tier_1.layers.<leaf> и возвращает координатор."""
    genome = copy.deepcopy(_GENOME)
    _set_leaf(genome, f"tier_1.layers.{leaf}", float(value))
    return _build_core(genome, tmp_path)._coordinator


def test_layer_params_drive_fast_interval(tmp_path: Path) -> None:
    """layers.* реально управляют интервалами слоёв (§0.6).

    fast_interval_ms(mode) = base / multiplier(mode); base из
    ``fast_interval_ms``, множители из ``fast_threat_multiplier``/
    ``fast_stability_multiplier``; ``medium_interval_ms``/``slow_interval_ms``
    кладутся в координатор в секундах. Каждый параметр меняет наблюдаемый
    интервал — значит, все пять действенны (пусть и вне 200-тикового цикла).
    """
    base = HomeostaticCore(prod_mode=False)._coordinator
    assert base.fast_interval_ms(Mode.PROTECTION) == pytest.approx(200.0 / 3.0)
    assert base.fast_interval_ms(Mode.STABILITY) == pytest.approx(200.0 / 0.2)
    assert base.fast_interval_ms(Mode.EXPLORATION) == pytest.approx(200.0)

    fast_base = _coordinator_with_layer(tmp_path, "fast_interval_ms", 300)
    assert fast_base.fast_interval_ms(Mode.EXPLORATION) == pytest.approx(300.0)

    threat_mult = _coordinator_with_layer(tmp_path, "fast_threat_multiplier", 6.0)
    assert threat_mult.fast_interval_ms(Mode.PROTECTION) == pytest.approx(200.0 / 6.0)

    stability_mult = _coordinator_with_layer(tmp_path, "fast_stability_multiplier", 0.4)
    assert stability_mult.fast_interval_ms(Mode.STABILITY) == pytest.approx(200.0 / 0.4)

    medium = _coordinator_with_layer(tmp_path, "medium_interval_ms", 3000)
    assert medium._medium_interval_s == pytest.approx(3.0)

    slow = _coordinator_with_layer(tmp_path, "slow_interval_ms", 900000)
    assert slow._slow_interval_s == pytest.approx(900.0)

