"""
tests/integration/test_state_coverage.py

Coverage guard: every Phase-0 state field h actually changes in a live run.

Runs 500 medium ticks of the real loop (in-memory facade, real genome / gains /
modes / trust / co-regulation / valence / shield / controller / endogenous /
layers / store) with a time-varying substrate and periodic external observations,
then asserts that each non-gated StateVector field (24 of 28) changes at least once.

A field that never changes is a dead contract entry: it is written by nobody and
silently drifts. Fields that are deliberately not driven on Phase 0 are excluded
with an explicit comment:

- ``proprio_ownership_error`` / ``proprio_agency_confidence`` — written by the
  proprioception module, which is Phase 1 (§3 group E);
- ``budget_margin`` — written by the external budget adaptor, Phase 2;
- ``chi_contradictions`` — written by the contradiction_tracker, Phase 3. Its
  Phase-0 proxy ``|PE_world − PE_user|`` was removed: the channel divergence is a
  derivative logged to ``metadata.pe_channel_divergence``, not a setpoint/Tier 0.

The harness drives the remaining 24 fields:
- 13 ``intero_*`` + ``viability_margin`` — via a time-varying substrate mock;
- ``sleep_pressure`` — medium-tick accumulation (§8.8);
- ``sigma_self/user/world/meta`` — efferent closure over chosen actions (§8.3);
- ``kappa_calibration`` — observational arc from ``observe()`` external referents
  (§8.3, §0.8);
- ``coreg_proximity/trust/separation`` — co-regulation time dynamics + contact
  and a single breach event;
- ``coreg_internalization`` — ``advance_internalization`` on sigma reduction (§8.6).
"""

import math
import random
from dataclasses import replace
from typing import Any, cast

from homeostatic_core import HomeostaticCore
from homeostatic_core.types import StateVector


# Поля, которые на Фазе 0 не пишутся по спеке (контракт данных сохранён).
PHASE_1_FIELDS = frozenset({"proprio_ownership_error", "proprio_agency_confidence"})
PHASE_2_FIELDS = frozenset({"budget_margin"})
# Фаза 3: chi_contradictions пишет contradiction_tracker. На Фазе 0 поле остаётся
# 0.0 (прокси |PE_world − PE_user| удалён; рассинхрон каналов — в metadata).
PHASE_3_FIELDS = frozenset({"chi_contradictions"})


class _TimeVaryingIntero:
    """Субстрат, меняющийся от тика к тику (все 13 ``intero_*`` + margin).

    Заменяет ``InteroceptionManager`` в fast-слое: ``apply(h, tick)`` возвращает
    новый h с детерминированно варьирующимися значениями (синусоиды с разными
    фазами и безопасными амплитудами). Так каждое поле группы A реально
    меняется за прогон — «субстрат дышит», как настоящие датчики.
    """

    def __init__(self) -> None:
        # (ключ, база, амплитуда, частота, фаза) — все значения остаются < 0.5,
        # чтобы не задевать односторонний интеро-член F и не поднимать threat.
        self._specs = (
            ("intero_cpu_temp", 0.25, 0.10, 0.05, 0.0),
            ("intero_gpu_temp", 0.30, 0.08, 0.07, 1.0),
            ("intero_cpu_load", 0.20, 0.08, 0.04, 0.0),
            ("intero_gpu_load", 0.22, 0.06, 0.06, 2.0),
            ("intero_gpu_mem", 0.40, 0.04, 0.03, 0.0),
            ("intero_ram_pressure", 0.35, 0.08, 0.05, 0.5),
            ("intero_disk_space", 0.30, 0.04, 0.02, 0.0),
            ("intero_disk_io", 0.15, 0.08, 0.08, 0.0),
            ("intero_power_draw", 0.40, 0.06, 0.05, 1.5),
            ("intero_net_latency", 0.10, 0.04, 0.09, 0.0),
            ("intero_model_latency", 0.20, 0.06, 0.04, 0.7),
            ("intero_storage_risk", 0.05, 0.02, 0.06, 0.0),
            ("intero_restart_pressure", 0.10, 0.04, 0.03, 2.5),
        )

    def apply(self, h: StateVector, tick: int = 0) -> StateVector:
        t = float(tick)
        updates: dict[str, float] = {}
        for key, base, amp, freq, phase in self._specs:
            updates[key] = base + amp * math.sin(freq * t + phase)
        # viability_margin колеблется в [0.90, 1.00] (в полосе [0.20, 1.00]).
        updates["viability_margin"] = 0.95 + 0.05 * math.cos(0.05 * t)
        return replace(h, **updates)


def _inject_time_varying(core: HomeostaticCore) -> None:
    """Подменяет ТОЛЬКО интероцепцию у fast-слоя (щит/контроллер — реальные)."""
    core._fast._interoception = cast(Any, _TimeVaryingIntero())


def test_all_phase0_fields_change_over_500_ticks() -> None:
    """500 тиков реального контура: каждое не-gated поле h менялось хотя бы раз."""
    # ε-greedy в контроллере использует модульный random: фиксируем seed, чтобы
    # прогон был детерминированным (тест про покрытие полей, а не про случайность).
    random.seed(1337)
    core = HomeostaticCore(prod_mode=False)
    core.register_caregiver("cg", reliability=0.70)
    _inject_time_varying(core)

    checked = [
        name
        for name in StateVector.field_names()
        if name not in PHASE_1_FIELDS
        and name not in PHASE_2_FIELDS
        and name not in PHASE_3_FIELDS
    ]
    baseline = StateVector().to_dict()  # дефолтные значения — точка отсчёта
    changed: set[str] = set()

    for i in range(500):
        if i % 7 == 0:
            core.notify_contact("cg")  # близость/сепарация/доверие канала
        if i == 200:
            # Одно нарушение доверия: ядро меняет coreg_trust (§8.5, on_breach).
            cast(Any, core)._coreg.on_breach("cg")
        # Небольшой, но ненулевой рассинхрон каналов → PE → kappa_calibration.
        # chi_contradictions остаётся 0.0 (Фаза 3); рассинхрон идёт в metadata.
        core.observe(0.4 if i % 2 == 0 else 0.6, "user", "factual")
        core.observe(0.45 if i % 2 == 0 else 0.55, "internet", "factual")
        core.tick(now_ts=1000.0 + i)

        h = core.get_state()
        for name in checked:
            if getattr(h, name) != baseline[name]:
                changed.add(name)

    not_changed = [name for name in checked if name not in changed]
    assert not not_changed, (
        "These Phase-0 h fields never changed over 500 ticks "
        "(dead state — nobody writes them):\n" + "\n".join(not_changed)
    )
