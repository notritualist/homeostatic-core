"""
tests/unit/test_modes.py

Unit tests for the Phase 0.7 mode system, DB-free.

11 tests cover §6: immediate PROTECTION on a Tier 0 violation, dwell-based
transitions for soft thresholds (high threat, separation, band error), the
hysteresis state machine, action sets (subsets of ACTIVE_ACTIONS, REFUSE never
allowed) and the layer schedule.

Mode tests build an explicit in-band StateVector: StateVector defaults have the
epistemic setpoints out of band, which would otherwise force EXPLORATION.
"""

from dataclasses import replace

import pytest

from homeostatic_core.genome_registry import GenomeRegistry
from homeostatic_core.modes import ModeSystem
from homeostatic_core.types import ACTIVE_ACTIONS, Action, GainVector, Mode, StateVector


@pytest.fixture(scope="module")
def genome():
    registry = GenomeRegistry()
    registry.load_yaml()
    return registry


def _in_band_h() -> StateVector:
    """Вектор состояния, у которого все 14 сетпоинтов ВНУТРИ полос (E_band=0)."""
    return StateVector(
        sigma_self=0.3,
        sigma_user=0.4,
        sigma_world=0.3,
        kappa_calibration=0.05,
        chi_contradictions=0.0,
        sigma_meta=0.4,
        budget_margin=1.0,
        sleep_pressure=0.0,
        viability_margin=1.0,
        coreg_proximity=1.0,
        coreg_trust=0.8,
        coreg_separation=0.0,
        proprio_ownership_error=0.0,
        proprio_agency_confidence=0.5,
    )


def _no_threat() -> GainVector:
    return GainVector(threat_gain=0.0)


def test_protection_on_violation(genome):
    """Tier 0 нарушение → PROTECTION НЕМЕДЛЕННО, за один тик (без гистерезиса)."""
    system = ModeSystem(genome)
    mode = system.evaluate(_in_band_h(), _no_threat(), ["viability_floor"])
    assert mode == Mode.PROTECTION


def test_protection_on_high_threat(genome):
    """threat > 0.5 (мягкий порог) → PROTECTION только после min_dwell=3 тиков."""
    system = ModeSystem(genome)
    h, g = _in_band_h(), GainVector(threat_gain=0.6)
    assert system.evaluate(h, g, []) == Mode.STABILITY
    assert system.evaluate(h, g, []) == Mode.STABILITY
    assert system.evaluate(h, g, []) == Mode.PROTECTION


def test_protection_on_separation(genome):
    """separation > 0.7 → PROTECTION после min_dwell тиков."""
    system = ModeSystem(genome)
    h, g = replace(_in_band_h(), coreg_separation=0.8), _no_threat()
    assert system.evaluate(h, g, []) == Mode.STABILITY
    assert system.evaluate(h, g, []) == Mode.STABILITY
    assert system.evaluate(h, g, []) == Mode.PROTECTION


def test_exploration_on_band_error(genome):
    """Один сетпоинт сильно вне полосы → band_error 0.16 > 0.15 → EXPLORATION."""
    system = ModeSystem(genome)
    # kappa_calibration вне [0,0.1] на 0.4 → ρ=(0.5-0.1)²=0.16 > 0.15.
    h, g = replace(_in_band_h(), kappa_calibration=0.5), _no_threat()
    assert system.evaluate(h, g, []) == Mode.STABILITY
    assert system.evaluate(h, g, []) == Mode.STABILITY
    assert system.evaluate(h, g, []) == Mode.EXPLORATION


def test_stability_otherwise(genome):
    """Спокойное состояние, всё в полосе → STABILITY."""
    system = ModeSystem(genome)
    assert system.evaluate(_in_band_h(), _no_threat(), []) == Mode.STABILITY


def test_protection_not_entered_at_normal_state(genome):
    """Нормальное состояние не уводит в PROTECTION даже за много тиков."""
    system = ModeSystem(genome)
    for _ in range(5):
        assert system.evaluate(_in_band_h(), _no_threat(), []) == Mode.STABILITY


def test_hysteresis_prevents_flapping(genome):
    """Точная последовательность: 2 тика не переключают, 3-й переключает."""
    system = ModeSystem(genome)
    h_n, g_n = _in_band_h(), _no_threat()
    h_t, g_t = _in_band_h(), GainVector(threat_gain=0.6)

    assert system.evaluate(h_n, g_n, []) == Mode.STABILITY   # ticks=1
    assert system.evaluate(h_t, g_t, []) == Mode.STABILITY   # counter=1
    assert system.evaluate(h_t, g_t, []) == Mode.STABILITY   # counter=2
    assert system.evaluate(h_t, g_t, []) == Mode.PROTECTION  # counter=3 → смена
    assert system.ticks_in_current == 1                       # сброшен при смене

    assert system.evaluate(h_n, g_n, []) == Mode.PROTECTION  # counter=1
    assert system.evaluate(h_n, g_n, []) == Mode.PROTECTION  # counter=2
    assert system.evaluate(h_n, g_n, []) == Mode.STABILITY   # counter=3 → смена
    assert system.ticks_in_current == 1


def test_allowed_actions_uses_active_actions(genome):
    """Действия каждого режима — подмножество ACTIVE_ACTIONS."""
    system = ModeSystem(genome)
    for mode in (Mode.PROTECTION, Mode.EXPLORATION, Mode.STABILITY):
        assert system.allowed_actions(mode) <= ACTIVE_ACTIONS


def test_refuse_not_in_any_mode(genome):
    """REFUSE недоступен ни в одном режиме (только щит выдаёт его)."""
    system = ModeSystem(genome)
    for mode in (Mode.PROTECTION, Mode.EXPLORATION, Mode.STABILITY):
        assert Action.REFUSE not in system.allowed_actions(mode)


def test_layer_schedule_protection_micro_active(genome):
    """В PROTECTION медленный слой переходит в micro_active."""
    system = ModeSystem(genome)
    assert system.layer_schedule(Mode.PROTECTION)["slow"] == "micro_active"


def test_layer_schedule_values(genome):
    """Точные множители fast и команды slow по всем трём режимам (§6)."""
    system = ModeSystem(genome)
    assert system.layer_schedule(Mode.PROTECTION) == {
        "fast": 3.0, "medium": 1.0, "slow": "micro_active",
    }
    assert system.layer_schedule(Mode.EXPLORATION) == {
        "fast": 1.0, "medium": 1.0, "slow": "active",
    }
    assert system.layer_schedule(Mode.STABILITY) == {
        "fast": 0.2, "medium": 1.0, "slow": "sleep_cycle",
    }
