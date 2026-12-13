"""
tests/integration/test_chi_proxy_removal.py

Regression tests: chi_contradictions is no longer a Phase-0 Tier-0 proxy.

chi_contradictions = |PE_world − PE_user| used to be derived by the facade's
observational arc (observe()) and applied to h on the next medium tick. A
legitimate channel asymmetry (reliable user, noisy world) pushed chi past the
Tier-0 coherence_ceiling (chi <= 0.80) and forced an immediate PROTECTION with
valence −1 — re-gluing what §0.8 split.

After the fix:
- the observational arc writes only kappa_calibration;
- chi_contradictions stays 0.0 until the contradiction_tracker (Phase 3);
- the channel divergence |PE_world − PE_user| is logged to
  metadata.pe_channel_divergence (a derivative, not a setpoint, not Tier 0).

All tests are DB-free (in-memory facade) with a deterministic substrate mock.
"""

__version__ = "1.0.0"
__description__ = "Regression tests for removing the chi_contradictions Tier-0 proxy"

from dataclasses import replace
from typing import Any, cast

import pytest

from homeostatic_core import HomeostaticCore
from homeostatic_core.types import Mode, PredictionError, StateVector


class _MockIntero:
    """Duck-typed ``InteroceptionManager``: keeps h, overrides given intero fields.

    По контракту ``apply(h, tick)`` возвращает новый вектор: переопределяет только
    переданные поля (по умолчанию ничего), поэтому субстрат остаётся детерминированным
    и «здоровым» (intero=0.0, viability_margin=1.0).
    """

    def __init__(self, **overrides: float) -> None:
        self._overrides = overrides

    def apply(self, h: StateVector, tick: int = 0) -> StateVector:
        return replace(h, **self._overrides)


def _inject_intero(core: HomeostaticCore, **overrides: float) -> None:
    """Подменяет ТОЛЬКО интероцепцию у fast-слоя (щит/контроллер — реальные)."""
    core._fast._interoception = cast(Any, _MockIntero(**overrides))


def _set_asymmetric_pe(
    core: HomeostaticCore, pe_user: float, pe_world: float
) -> None:
    """Задаёт раздельные каналы PE асимметричной парой БЕЗ пересчёта.

    Имитирует сценарий «надёжный пользователь, шумный мир»: канал user маленький,
    канал world большой. Значение сохраняем и во фасаде, и в medium-слое — именно
    medium-слой пишет ``record.pe`` и ``metadata.pe_channel_divergence``.
    """
    pe = PredictionError(pe_user=pe_user, pe_world=pe_world)
    core._pe = pe
    cast(Any, core)._medium._pe = pe


def test_chi_stays_zero_without_contradiction_tracker() -> None:
    """Наблюдательная дуга оставляет chi_contradictions = 0.0 (поле Фазы 3)."""
    core = HomeostaticCore(prod_mode=False)
    _inject_intero(core)

    # Разнонаправленные наблюдения: раньше раскачивали chi через |PE_world−PE_user|.
    for i in range(50):
        core.observe(0.1 if i % 2 == 0 else 0.9, "user", "factual")
        core.observe(0.9 if i % 2 == 0 else 0.1, "internet", "factual")
        core.tick(now_ts=1000.0 + i)
        assert core.get_state().chi_contradictions == 0.0


def test_pe_divergence_in_metadata() -> None:
    """Рассинхрон |PE_world − PE_user| пишется в metadata.pe_channel_divergence."""
    core = HomeostaticCore(prod_mode=False)
    _inject_intero(core)
    _set_asymmetric_pe(core, pe_user=0.05, pe_world=0.95)

    core.tick(now_ts=1000.0)

    record = core._state_store.read_full_latest()
    assert record is not None
    assert "pe_channel_divergence" in (record.metadata or {})
    divergence = record.metadata["pe_channel_divergence"]
    # Metadata отражает записанные каналы PE (это производная, не само-оценка h).
    assert divergence == pytest.approx(abs(record.pe.pe_world - record.pe.pe_user))
    assert divergence == pytest.approx(0.90)
    # Рассинхрон НЕ протекает в сетпоинт chi_contradictions (он остаётся 0.0).
    assert record.h.chi_contradictions == 0.0


def test_asymmetric_channels_do_not_trigger_protection() -> None:
    """Законная асимметрия (PE_user=0.05, PE_world=0.95) → 0 PROTECTION за 200 тиков."""
    core = HomeostaticCore(prod_mode=False)
    _inject_intero(core)  # здоровый субстрат
    _set_asymmetric_pe(core, pe_user=0.05, pe_world=0.95)

    for i in range(200):
        core.tick(now_ts=1000.0 + i)
        assert core.get_mode() != Mode.PROTECTION
        assert core.get_state().chi_contradictions == 0.0
