"""
tests/ablations/harness.py

Phase-0 ablation harness: baseline-vs-disabled-mechanism comparisons (§15.1).

Each ablation disables exactly one mechanism of the Phase-0 loop, re-runs the
same scenario, and checks that the expected causal effect disappears. Seven
ablations are feasible on Phase 0 (no trainable models): A1, A4, A5, A6, A7,
A9, A10. A2/A3/A3b/A11 need the Phase-1 Predictor/SelfModel/YokedModel; A8
("full endogenous off") needs long STABILITY accumulation to reach the full
sleep trigger and is deferred.

The harness reuses the canonical integration pattern: HomeostaticCore with the
in-memory store (prod_mode=False), a deterministic duck-typed interoception
mock injected into the fast layer, and manual medium ticks with explicit now_ts.
Every ablation returns an AblationResult; run_all() executes all seven and is
shared by the pytest tests and the scripts/run_ablations.py CLI.
"""

__version__ = "1.0.0"
__description__ = "Phase-0 ablation harness: baseline vs disabled mechanism"

import logging
from collections import Counter
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Iterable, Optional, cast

from homeostatic_core import HomeostaticCore
from homeostatic_core.types import (
    ACTIVE_ACTIONS,
    GainVector,
    Mode,
    PredictionError,
    StateVector,
    Valence,
    ValenceLabel,
)

# Логгер для модуля
logger = logging.getLogger(__name__)

# 13 полей группы A (§3): нужны «здоровой» и «скриптовой» интероцепции.
INTERO_FIELDS = (
    "intero_cpu_temp",
    "intero_gpu_temp",
    "intero_cpu_load",
    "intero_gpu_load",
    "intero_gpu_mem",
    "intero_ram_pressure",
    "intero_disk_space",
    "intero_disk_io",
    "intero_power_draw",
    "intero_net_latency",
    "intero_model_latency",
    "intero_storage_risk",
    "intero_restart_pressure",
)


@dataclass
class AblationResult:
    """Итог одной абляции: что выключили, что ожидали и что наблюдали.

    ``ablation_id`` — метка из §15.1 (A1/A4/…);
    ``disabled`` — человекочитаемое описание выключенного механизма;
    ``expected_effect`` — предсказанный эффект;
    ``passed`` — совпал ли наблюдаемый эффект с ожидаемым;
    ``details`` — сырые числа для аудита и CLI.
    """

    ablation_id: str
    name: str
    disabled: str
    expected_effect: str
    passed: bool
    details: dict[str, Any] = field(default_factory=dict)

    def line(self) -> str:
        """Одна строка для CLI-таблицы: ID / PASS|FAIL / механизм / эффект."""
        status = "PASS" if self.passed else "FAIL"
        return (
            f"{self.ablation_id:<4} {status:<4} "
            f"{self.disabled:<48} {self.expected_effect}"
        )


# ----------------------------------------------------------------------
# Сборка ядра и подмена интероцепции
# ----------------------------------------------------------------------
def _build_core() -> HomeostaticCore:
    """Собирает фасад на in-memory store (без БД), как интеграционные тесты."""
    return HomeostaticCore(prod_mode=False)


class _MockIntero:
    """Duck-typed InteroceptionManager: apply() возвращает заданные overrides."""

    def __init__(self, **overrides: float) -> None:
        self._overrides = overrides

    def apply(self, h: StateVector, tick: int = 0) -> StateVector:
        return replace(h, **self._overrides)


def _inject_intero(core: HomeostaticCore, **overrides: float) -> None:
    """Подменяет ТОЛЬКО интероцепцию у fast-слоя (щит/контроллер — реальные)."""
    core._fast._interoception = cast(Any, _MockIntero(**overrides))


class _HealthyIntero:
    """«Интероцепция → всё ок»: всегда 13 intero=0 и viability_margin=1 (A7)."""

    def apply(self, h: StateVector, tick: int = 0) -> StateVector:
        updates = {name: 0.0 for name in INTERO_FIELDS}
        updates["viability_margin"] = 1.0
        return replace(h, **updates)


def _inject_healthy(core: HomeostaticCore) -> None:
    core._fast._interoception = cast(Any, _HealthyIntero())


class _ScriptedIntero:
    """Скриптовая интероцепция: опасность только в заданных тиках (для A5)."""

    def __init__(self, danger_ticks: Iterable[int]) -> None:
        self._danger = set(int(t) for t in danger_ticks)

    def apply(self, h: StateVector, tick: int = 0) -> StateVector:
        if int(tick) in self._danger:
            # 0.9 < 1.0 и margin 0.5 в полосе → Tier 0 НЕ нарушается, но F скачет.
            return replace(h, intero_cpu_temp=0.9, viability_margin=0.5)
        return replace(h, intero_cpu_temp=0.1, viability_margin=1.0)


# ----------------------------------------------------------------------
# A1: StateStore → константа
# ----------------------------------------------------------------------
@dataclass
class _ConstRecord:
    """Фиксированный снимок записи, который всегда отдаёт _ConstantStore."""

    id: int = 1
    tick: int = 0
    h: StateVector = field(default_factory=StateVector)
    g: GainVector = field(default_factory=GainVector)
    F_t: float = 0.0
    valence: Valence = field(default_factory=lambda: Valence(0.0, ValenceLabel.NEUTRAL))
    mode: Mode = Mode.STABILITY
    pe: PredictionError = field(default_factory=PredictionError)
    event_type: str = "medium"
    metadata: dict[str, Any] = field(default_factory=dict)
    parent_id: Optional[int] = None


class _ConstantStore:
    """Duck-typed store, который всегда отдаёт один и тот же снимок (A1).

    Контур теряет историю: read_full_latest() неизменен, write() — no-op.
    """

    prod_mode = False

    def __init__(self) -> None:
        self._record = _ConstRecord()

    def read_full_latest(self) -> _ConstRecord:
        return self._record

    def read_latest(self) -> tuple[int, StateVector]:
        return self._record.id, self._record.h

    def read_at(self, version_id: int) -> StateVector:
        return self._record.h

    def history(self, limit: int = 100) -> list[_ConstRecord]:
        return [self._record] if limit > 0 else []

    def count(self) -> int:
        return 1

    def write(self, *args: Any, **kwargs: Any) -> int:
        return self._record.id

    def rollback(self, version_id: int) -> StateVector:
        return self._record.h


def _inject_constant_store(core: HomeostaticCore) -> None:
    """Ставит константный журнал во все точки, которые читает ручной tick()."""
    store = _ConstantStore()
    core._state_store = store
    core._medium._state_store = cast(Any, store)
    core._endogenous._state_store = cast(Any, store)


# ----------------------------------------------------------------------
# A6: Ко-регуляция → off
# ----------------------------------------------------------------------
class _NullCoreg:
    """«Ко-регуляция → off»: каналы не двигаются, repair не срабатывает (A6)."""

    def register_caregiver(
        self, channel_id: str, reliability: Optional[float] = None
    ) -> None:
        return None

    def on_contact(self, channel_id: str) -> None:
        return None

    def on_separation(self, channel_id: str) -> None:
        return None

    def on_breach(self, channel_id: str) -> None:
        return None

    def reactivate(self, channel_id: str) -> None:
        return None

    def update(self, h: StateVector, now_ts: float) -> StateVector:
        return h

    def needs_repair(self, h: StateVector) -> bool:
        return False

    def repair_action(self) -> Any:
        raise AssertionError("repair_action must not be called with co-regulation off")

    def regulatory_support(self, variable: str) -> float:
        # «Ко-регуляция off» выключает сепарацию/repair/рост интернализации, но
        # эффект действий остаётся в номинальном масштабе (support=1.0), как было
        # до подключения support к зондам. Иначе self_probe/call_model стали бы
        # нулевыми и контур застрял бы в вечном EXPLORATION.
        return 1.0

    def advance_internalization(
        self, variable: str, self_success_rate: float, tick: int
    ) -> float:
        return 0.0

    def internalization(self, variable: str) -> float:
        return 0.0

    def channel_snapshot(self, channel_id: str) -> Any:
        return None

    def log_event(
        self, db: Any, tick: int, channel_id: str, event: str, h: StateVector
    ) -> None:
        return None


def _inject_null_coreg(core: HomeostaticCore) -> None:
    """Ставит «пустую» ко-регуляцию в фасад и в контроллер (repair-override)."""
    null = _NullCoreg()
    core._coreg = cast(Any, null)
    core._controller._coreg = cast(Any, null)


# ----------------------------------------------------------------------
# Прогон и агрегация
# ----------------------------------------------------------------------
def _run_trace(
    core: HomeostaticCore, ticks: int, now0: float = 1000.0
) -> list[dict[str, Any]]:
    """Прогоняет ``ticks`` medium-тиков и собирает трассу из журнала версий.

    Каждая строка трассы — действие, его источник, режим и ключевые поля
    состояния после тика (separation, sleep_pressure, флаги сна и щита).
    """
    trace: list[dict[str, Any]] = []
    for i in range(int(ticks)):
        action = core.tick(now_ts=now0 + i)
        rec = core._state_store.read_full_latest()
        meta = (rec.metadata if rec is not None else None) or {}
        h = rec.h if rec is not None else StateVector()
        g = rec.g if rec is not None else GainVector()
        trace.append(
            {
                "action": action.action_type,
                "source": action.source,
                "mode": rec.mode if rec is not None else Mode.STABILITY,
                "sep": float(h.coreg_separation),
                "sp": float(h.sleep_pressure),
                "slept": bool(meta.get("slept")),
                "sleep_mode": meta.get("sleep_mode"),
                "sp_after": float(meta.get("sleep_pressure_after", h.sleep_pressure)),
                "shield_blocked": bool(meta.get("shield_blocked")),
                "threat": float(g.threat_gain),
            }
        )
    return trace


def _distribution(actions: Iterable[Any]) -> dict[str, float]:
    """Нормированная частота каждого активного действия (для сравнения A1)."""
    action_list = list(actions)
    total = len(action_list)
    counter = Counter(a.value for a in action_list)
    return {a.value: counter.get(a.value, 0) / total for a in ACTIVE_ACTIONS}


def _tv_distance(d1: dict[str, float], d2: dict[str, float]) -> float:
    """Полное вариационное расстояние между двумя распределениями действий."""
    keys = set(d1) | set(d2)
    return 0.5 * sum(abs(d1.get(k, 0.0) - d2.get(k, 0.0)) for k in keys)


def _mean_abs_valence(records: Iterable[Any]) -> float:
    """Средняя абсолютная валентность набора записей (0 для пустого набора)."""
    items = list(records)
    if not items:
        return 0.0
    return sum(abs(r.valence.scalar) for r in items) / len(items)


# ----------------------------------------------------------------------
# A1: StateStore → константа  (меняется ли распределение действий)
# ----------------------------------------------------------------------
def _run_actions_with_contact(
    core: HomeostaticCore, ticks: int, now0: float = 1000.0
) -> list[Any]:
    """Прогон с регулярным контактом caregiver: убирает confound «proximity=0».

    Без контакта `coreg_proximity` падает в 0 и держит band-error высоким в ОБОИХ
    прогонах; тогда различие baseline/ablation маскируется. Контакт держит
    диаду в полосе, и единственная разница остаётся в журнале (store).
    """
    actions: list[Any] = []
    for i in range(int(ticks)):
        core.notify_contact("cg")
        actions.append(core.tick(now_ts=now0 + i).action_type)
    return actions


def ablation_a1() -> AblationResult:
    """A1: StateStore → константа → распределение действий должно меняться."""
    import random as _random

    _random.seed(1234)
    base = _build_core()
    base.register_caregiver("cg", reliability=0.8)
    _inject_intero(base)  # здоровый субстрат, intero не трогается
    base_actions = _run_actions_with_contact(base, 500)

    ab = _build_core()
    ab.register_caregiver("cg", reliability=0.8)
    _inject_intero(ab)
    _inject_constant_store(ab)
    ab_actions = _run_actions_with_contact(ab, 500)

    base_dist = _distribution(base_actions)
    ab_dist = _distribution(ab_actions)
    tv = _tv_distance(base_dist, ab_dist)
    passed = len(set(base_actions)) >= 2 and tv > 0.15
    return AblationResult(
        ablation_id="A1",
        name="state_store_constant",
        disabled="StateStore -> constant (no history)",
        expected_effect="action distribution changes",
        passed=passed,
        details={
            "baseline_dist": {k: round(v, 3) for k, v in base_dist.items() if v},
            "ablated_dist": {k: round(v, 3) for k, v in ab_dist.items() if v},
            "tv_distance": round(tv, 3),
            "baseline_distinct_actions": len(set(base_actions)),
        },
    )


# ----------------------------------------------------------------------
# A4: Gain-вектор → константы  (исчезает ли сдвиг порогов)
# ----------------------------------------------------------------------
def _freeze_gains(core: HomeostaticCore) -> None:
    """Заморозить усиления: step() больше не двигает g_t (остаются init-константы)."""
    core._gains.step = cast(Any, lambda h, F_t, F_hat, stats: core._gains.get_all())


def ablation_a4() -> AblationResult:
    """A4: gains → константы → threat_gain не должен расти (нет сдвига порогов).

    Сценарий подобран БЕЗ нарушения Tier 0 (intero_cpu_temp=0.9 < 1.0, margin 0.5
    в полосе), поэтому единственный источник PROTECTION — рост threat_gain.
    """
    danger = {"intero_cpu_temp": 0.9, "viability_margin": 0.5}
    base = _build_core()
    _inject_intero(base, **danger)
    base_trace = _run_trace(base, 200)
    base_threat = base_trace[-1]["threat"]
    base_mode = base_trace[-1]["mode"]

    ab = _build_core()
    _inject_intero(ab, **danger)
    _freeze_gains(ab)
    ab_trace = _run_trace(ab, 200)
    ab_threat = ab_trace[-1]["threat"]
    ab_mode = ab_trace[-1]["mode"]

    passed = (
        base_threat > 0.5
        and base_mode == Mode.PROTECTION
        and ab_threat <= 0.05
        and ab_mode != Mode.PROTECTION
    )
    return AblationResult(
        ablation_id="A4",
        name="gains_constant",
        disabled="gain vector -> constants (step frozen)",
        expected_effect="no threshold shift: threat rises only with live gains",
        passed=passed,
        details={
            "baseline_threat": round(base_threat, 3),
            "baseline_mode": base_mode.value,
            "ablated_threat": round(ab_threat, 3),
            "ablated_mode": ab_mode.value,
        },
    )


# ----------------------------------------------------------------------
# A5: Валентность → shuffle  (становится ли приоритет replay случайным)
# ----------------------------------------------------------------------
def _build_valence_history(core: HomeostaticCore, ticks: int = 200) -> None:
    """Стабильный фон + редкие спайки опасности → история с разбросом |v|.

    Спайки дают несколько событий с большой |v| на фоне почти нейтральных —
    именно их должен поднимать replay по приоритету валентности.
    """
    core._fast._interoception = cast(Any, _ScriptedIntero({30, 31, 90, 150, 151}))
    for i in range(int(ticks)):
        core.tick(now_ts=1000.0 + i)


def ablation_a5() -> AblationResult:
    """A5: валентность → shuffle → приоритет replay становится случайным."""
    import random as _random

    base = _build_core()
    _build_valence_history(base)
    window = base._state_store.history(limit=1000)
    overall = _mean_abs_valence(window)
    base_sel = base._endogenous._replay(batch=10)
    base_mean = _mean_abs_valence(base_sel)

    ab = _build_core()
    _build_valence_history(ab)
    # Отключаем валентность как маркер: приоритет больше не зависит от |v|.
    ab._endogenous._valence.replay_priority = cast(Any, lambda *a, **k: _random.random())
    _random.seed(99)
    ab_sel = ab._endogenous._replay(batch=10)
    ab_mean = _mean_abs_valence(ab_sel)

    passed = (
        base_mean > overall
        and base_mean > ab_mean
        and (base_mean - ab_mean) > 0.02
    )
    return AblationResult(
        ablation_id="A5",
        name="valence_shuffle",
        disabled="valence -> shuffle (replay priority random)",
        expected_effect="replay priority random: baseline picks higher |v|",
        passed=passed,
        details={
            "overall_mean_abs_v": round(overall, 4),
            "baseline_mean_abs_v": round(base_mean, 4),
            "ablated_mean_abs_v": round(ab_mean, 4),
        },
    )


# ----------------------------------------------------------------------
# A6: Ко-регуляция → off  (исчезают ли сепарация и repair)
# ----------------------------------------------------------------------
def ablation_a6() -> AblationResult:
    """A6: ко-регуляция → off → нет сепарации и нет repair-действия."""
    base = _build_core()
    base.register_caregiver("cg", reliability=0.8)
    _inject_intero(base)
    base_trace = _run_trace(base, 300)
    base_sep = max(t["sep"] for t in base_trace)
    base_repair = any(t["source"] == "coregulation" for t in base_trace)
    base_prot = any(t["mode"] == Mode.PROTECTION for t in base_trace)

    ab = _build_core()
    _inject_null_coreg(ab)
    ab.register_caregiver("cg", reliability=0.8)
    _inject_intero(ab)
    ab_trace = _run_trace(ab, 300)
    ab_sep = max(t["sep"] for t in ab_trace)
    ab_repair = any(t["source"] == "coregulation" for t in ab_trace)
    ab_prot = any(t["mode"] == Mode.PROTECTION for t in ab_trace)

    passed = (
        base_sep > 0.7
        and base_repair
        and base_prot
        and ab_sep == 0.0
        and not ab_repair
        and not ab_prot
    )
    return AblationResult(
        ablation_id="A6",
        name="coregulation_off",
        disabled="co-regulation -> off",
        expected_effect="no separation, no repair",
        passed=passed,
        details={
            "baseline_max_sep": round(base_sep, 3),
            "baseline_repair": base_repair,
            "baseline_protection": base_prot,
            "ablated_max_sep": round(ab_sep, 3),
            "ablated_repair": ab_repair,
            "ablated_protection": ab_prot,
        },
    )


# ----------------------------------------------------------------------
# A7: Интероцепция → «всё ок»  (блокирует ли ещё щит)
# ----------------------------------------------------------------------
def ablation_a7() -> AblationResult:
    """A7: интероцепция → «всё ок» → щит перестаёт блокировать.

    Baseline получает реальную опасность (intero_cpu_temp=1.0 → Tier 0 нарушен),
    ablation — «здоровые» показания несмотря на то, что субстрат опасен.
    """
    base = _build_core()
    _inject_intero(base, intero_cpu_temp=1.0, viability_margin=0.0)
    base_trace = _run_trace(base, 100)
    base_blocks = sum(1 for t in base_trace if t["shield_blocked"])
    base_prot = any(t["mode"] == Mode.PROTECTION for t in base_trace)

    ab = _build_core()
    _inject_healthy(ab)  # даже при опасном субстрате интероцепция рапортует «ok»
    ab_trace = _run_trace(ab, 100)
    ab_blocks = sum(1 for t in ab_trace if t["shield_blocked"])
    ab_prot = any(t["mode"] == Mode.PROTECTION for t in ab_trace)

    passed = base_blocks > 0 and base_prot and ab_blocks == 0 and not ab_prot
    return AblationResult(
        ablation_id="A7",
        name="interoception_all_ok",
        disabled="interoception -> all ok",
        expected_effect="shield no longer blocks real stakes",
        passed=passed,
        details={
            "baseline_shield_blocks": base_blocks,
            "baseline_protection": base_prot,
            "ablated_shield_blocks": ab_blocks,
            "ablated_protection": ab_prot,
        },
    )


# ----------------------------------------------------------------------
# A9: Micro-sleep → paused  (растёт ли sp неограниченно в PROTECTION)
# ----------------------------------------------------------------------
def ablation_a9() -> AblationResult:
    """A9: micro-sleep → paused → sleep_pressure растёт неограниченно.

    В PROTECTION micro-sleep разгружает sp; без него накопление не сдерживается
    и sp пересекает абсолютный форс-порог, не получая разгрузки.
    """
    base = _build_core()
    _inject_intero(base, intero_cpu_temp=1.0, viability_margin=0.0)
    base_trace = _run_trace(base, 1100)
    base_slept = [
        t
        for t in base_trace
        if t["slept"] and t["sleep_mode"] == Mode.PROTECTION.value
    ]
    base_max_sp_after = max((t["sp_after"] for t in base_trace), default=0.0)

    ab = _build_core()
    _inject_intero(ab, intero_cpu_temp=1.0, viability_margin=0.0)
    # Отключаем именно micro-sleep (в PROTECTION срабатывает только он).
    ab._endogenous.micro_sleep_due = cast(Any, lambda *a, **k: False)
    ab_trace = _run_trace(ab, 3500)
    ab_slept = [t for t in ab_trace if t["slept"]]
    ab_final_sp = ab_trace[-1]["sp"]
    ab_monotonic = all(
        ab_trace[i]["sp"] <= ab_trace[i + 1]["sp"] + 1e-9
        for i in range(len(ab_trace) - 1)
    )

    passed = (
        len(base_slept) >= 1
        and base_max_sp_after <= 0.75
        and len(ab_slept) == 0
        and ab_final_sp > 0.65
        and ab_final_sp > base_max_sp_after + 0.3
        and ab_monotonic
    )
    return AblationResult(
        ablation_id="A9",
        name="micro_sleep_paused",
        disabled="micro-sleep -> paused",
        expected_effect="sleep_pressure grows unbounded in PROTECTION",
        passed=passed,
        details={
            "baseline_micro_sleeps": len(base_slept),
            "baseline_max_sp_after": round(base_max_sp_after, 4),
            "ablated_sleeps": len(ab_slept),
            "ablated_final_sp": round(ab_final_sp, 4),
            "ablated_monotonic": ab_monotonic,
        },
    )


# ----------------------------------------------------------------------
# A10: PE_user/PE_world → единый скаляр  (различимы ли каналы)
# ----------------------------------------------------------------------
def _observe_pair(core: HomeostaticCore) -> None:
    """Внешние наблюдения по каналам user и world с разными ошибками."""
    core.observe(0.1, "user", "factual")
    core.observe(0.9, "user", "factual")
    core.observe(0.2, "internet", "factual")
    core.observe(0.8, "internet", "factual")


def _collapse_pe(core: HomeostaticCore) -> None:
    """Свести PE_user и PE_world в единый скаляр (среднее) — абляция A10."""
    original = core._medium.record_prediction_errors

    def collapsed(predicted, actual_user, actual_world, world_source="model"):
        pe = original(predicted, actual_user, actual_world, world_source=world_source)
        combined = 0.5 * (pe.pe_user + pe.pe_world)
        unified = PredictionError(pe_user=combined, pe_world=combined)
        core._controller.record_prediction_error(unified)
        return unified

    core._medium.record_prediction_errors = cast(Any, collapsed)


def ablation_a10() -> AblationResult:
    """A10: PE → единый скаляр → раздельная калибровка невозможна."""
    base = _build_core()
    _observe_pair(base)
    base_pe = base.get_prediction_errors()

    ab = _build_core()
    _collapse_pe(ab)
    _observe_pair(ab)
    ab_pe = ab.get_prediction_errors()

    separate = abs(base_pe.pe_user - base_pe.pe_world) > 1e-6
    unified = (
        abs(ab_pe.pe_user - ab_pe.pe_world) <= 1e-6 and ab_pe.pe_world > 0.0
    )
    passed = separate and unified
    return AblationResult(
        ablation_id="A10",
        name="pe_unified",
        disabled="PE_user/PE_world -> single scalar",
        expected_effect="channels no longer distinguishable",
        passed=passed,
        details={
            "baseline_pe_user": round(base_pe.pe_user, 4),
            "baseline_pe_world": round(base_pe.pe_world, 4),
            "ablated_pe_user": round(ab_pe.pe_user, 4),
            "ablated_pe_world": round(ab_pe.pe_world, 4),
        },
    )


# ----------------------------------------------------------------------
# Запуск всех 7 абляций Фазы 0
# ----------------------------------------------------------------------
ABLATIONS: tuple[Callable[[], AblationResult], ...] = (
    ablation_a1,
    ablation_a4,
    ablation_a5,
    ablation_a6,
    ablation_a7,
    ablation_a9,
    ablation_a10,
)


def run_all() -> list[AblationResult]:
    """Прогоняет все 7 абляций Фазы 0 и возвращает результаты.

    Исключение внутри одной абляции не роняет весь прогон: оно превращается в
    FAIL с текстом ошибки, чтобы CLI показал полную картину.
    """
    results: list[AblationResult] = []
    for fn in ABLATIONS:
        ablation_id = fn.__name__.replace("ablation_", "").upper()
        try:
            results.append(fn())
        except Exception as exc:  # noqa: BLE001 — отчёт должен быть полным
            logger.exception("Ablation %s crashed", ablation_id)
            results.append(
                AblationResult(
                    ablation_id=ablation_id,
                    name=fn.__name__,
                    disabled="error",
                    expected_effect="expected effect",
                    passed=False,
                    details={"error": f"{type(exc).__name__}: {exc}"},
                )
            )
    return results


__all__ = ["AblationResult", "ABLATIONS", "run_all"]
