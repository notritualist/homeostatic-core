"""
tests/unit/test_viability_shield.py

Unit tests for the Phase 0.9a viability shield, DB-free.

Nine tests cover the fixed check order of §8.2 / principles #18, #27, #29:
Tier 0 violations are always reported first; the budget panic blocks only the
expensive actions; high threat blocks everything except the safe three; REFUSE
is blocked before phase 3 and allowed from phase 3; and the shield holds the
injected HeuristicTransition (one object shared with the controller).
"""

import pytest

from homeostatic_core.genome_registry import GenomeRegistry
from homeostatic_core.predictor import HeuristicTransition
from homeostatic_core.types import Action, GainVector, StateVector
from homeostatic_core.viability_shield import ViabilityShield


@pytest.fixture(scope="module")
def genome():
    registry = GenomeRegistry()
    registry.load_yaml()
    return registry


@pytest.fixture()
def heuristic():
    return HeuristicTransition()


def _shield(genome, heuristic, phase=0):
    return ViabilityShield(genome, heuristic=heuristic, phase=phase)


def _healthy() -> StateVector:
    """"Здоровое" состояние: все инварианты Tier 0 выполнены, budget=1.0."""
    return StateVector()


def _low_threat() -> GainVector:
    return GainVector(threat_gain=0.0)


def _high_threat() -> GainVector:
    return GainVector(threat_gain=0.6)


def test_allow_safe_action_when_healthy(genome, heuristic):
    """Здоровое состояние, обычный бюджет, низкий threat → действие не блокируется."""
    shield = _shield(genome, heuristic)
    result = shield.check(_healthy(), Action.SELF_PROBE, _low_threat())
    assert result.blocked is False
    assert result.fallback_action is None
    assert result.violations == []


def test_tier0_violation_blocks_with_wait_fallback(genome, heuristic):
    """Tier 0 нарушение → блок любого действия + fallback WAIT."""
    shield = _shield(genome, heuristic)
    h = StateVector(intero_cpu_temp=1.0)  # cpu_temp_ceiling нарушен
    result = shield.check(h, Action.WAIT, _low_threat())
    assert result.blocked is True
    assert result.fallback_action == Action.WAIT


def test_tier0_violations_reported(genome, heuristic):
    """Список violations содержит сообщение Tier 0 (проверяется первым)."""
    shield = _shield(genome, heuristic)
    h = StateVector(intero_cpu_temp=1.0)
    result = shield.check(h, Action.CALL_MODEL, _low_threat())
    assert "CPU temperature beyond danger" in result.violations


def test_real_stakes_gating_blocks_expensive_actions(genome, heuristic):
    """Бюджет ниже panic-порога → CALL_MODEL и CALL_INTERNET блокируются."""
    shield = _shield(genome, heuristic)
    h = StateVector(budget_margin=0.10)  # < 0.20, но >= 0.05 (не Tier 0)
    assert shield.check(h, Action.CALL_MODEL, _low_threat()).blocked is True
    assert shield.check(h, Action.CALL_INTERNET, _low_threat()).blocked is True


def test_budget_panic_allows_cheap_actions(genome, heuristic):
    """При низком бюджете дешёвые действия (WAIT/QUERY_USER/SAFE_PROBE) проходят."""
    shield = _shield(genome, heuristic)
    h = StateVector(budget_margin=0.10)
    assert shield.check(h, Action.WAIT, _low_threat()).blocked is False
    assert shield.check(h, Action.QUERY_USER, _low_threat()).blocked is False
    assert shield.check(h, Action.SAFE_PROBE, _low_threat()).blocked is False


def test_high_threat_blocks_exploration_actions(genome, heuristic):
    """threat > 0.5 → блок SELF_PROBE/CALL_MODEL/CALL_INTERNET, разрешены три безопасных."""
    shield = _shield(genome, heuristic)
    h, g = _healthy(), _high_threat()
    for action in (Action.SELF_PROBE, Action.CALL_MODEL, Action.CALL_INTERNET):
        assert shield.check(h, action, g).blocked is True
    for action in (Action.WAIT, Action.QUERY_USER, Action.SAFE_PROBE):
        assert shield.check(h, action, g).blocked is False


def test_refuse_blocked_before_phase_3(genome, heuristic):
    """REFUSE до Фазы 3 запрещён (дефолт phase=0) с fallback WAIT."""
    shield = _shield(genome, heuristic, phase=0)
    result = shield.check(_healthy(), Action.REFUSE, _low_threat())
    assert result.blocked is True
    assert result.fallback_action == Action.WAIT


def test_refuse_allowed_at_phase_3(genome, heuristic):
    """С Фазы 3 REFUSE разрешён — phase передаётся параметром check()."""
    shield = _shield(genome, heuristic, phase=0)
    result = shield.check(_healthy(), Action.REFUSE, _low_threat(), phase=3)
    assert result.blocked is False


def test_shield_uses_injected_heuristic(genome, heuristic):
    """Щит хранит ИМЕННО переданный HeuristicTransition (принцип #29)."""
    shield = _shield(genome, heuristic)
    assert shield.heuristic is heuristic
