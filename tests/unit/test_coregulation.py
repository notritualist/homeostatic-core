"""
tests/unit/test_coregulation.py

Unit tests for the Phase 0.8 co-regulation manager, DB-free.

The genome is loaded once from configs/genome.yaml; the co-regulation config is
passed as a plain dict (one test also loads the shipped YAML from disk). 11 tests
cover registration, contact reset, breach penalty, time-based separation growth
and proximity decay, multi-caregiver repair detection, internalization growth
with the plasticity window, the §8.6 support formula (using initial_support) and
repair_action().
"""

import math

import pytest

from homeostatic_core.coregulation import CoregulationManager, TrustedChannel
from homeostatic_core.genome_registry import GenomeRegistry
from homeostatic_core.types import Action, StateVector


CONFIG = {
    "version": 1,
    "caregivers": {
        "default_reliability": 0.80,
        "reliability_min": 0.10,
        "reliability_max": 1.00,
    },
    "separation": {"rate_per_sec": 0.005, "reset_on_contact": True, "threshold_repair": 0.50},
    "proximity": {"decay_per_sec": 0.010, "boost_on_contact": 1.00, "initial": 1.00},
    "trust": {"update_rate": 0.10, "penalty_on_breach": 0.15},
    "breach": {"decay_per_sec": 0.0005},
    "repair": {"action": "query_user"},
}


@pytest.fixture(scope="module")
def genome():
    """Геном ядра из YAML (без живой БД)."""
    registry = GenomeRegistry()
    registry.load_yaml()
    return registry


def _manager(genome):
    """Свежий менеджер с config-dict (геном нужен интернализации)."""
    return CoregulationManager(config=CONFIG, genome=genome)


def test_register_caregiver(genome):
    """Регистрация + дубликат ValueError; дефолтный YAML грузится; снапшот data-only."""
    default = CoregulationManager(genome=genome)  # дефолтный путь к YAML
    assert default._config.get("version") == 1

    mgr = _manager(genome)
    mgr.register_caregiver("alice", 0.8)
    state = mgr._channels["alice"]
    assert state.trust == pytest.approx(0.8)
    assert state.separation == 0.0
    assert state.proximity == 1.0
    assert state.is_active is True

    snap = mgr.channel_snapshot("alice")
    assert isinstance(snap, TrustedChannel)
    assert snap.reliability == pytest.approx(0.8)
    assert snap.breach_count == 0

    with pytest.raises(ValueError):
        mgr.register_caregiver("alice", 0.7)


def test_on_contact_resets_separation_and_sets_proximity(genome):
    """Контакт после разлуки: separation=0, proximity≈1; на неактивном — ValueError."""
    mgr = _manager(genome)
    mgr.register_caregiver("alice", 0.8)
    h = mgr.update(StateVector(), 1000.0)   # первый тик: dt=0
    h = mgr.update(h, 1100.0)               # dt=100: separation растёт, proximity падает
    assert h.coreg_separation > 0.0
    assert h.coreg_proximity < 1.0

    mgr.on_contact("alice")
    h = mgr.update(h, 1101.0)               # dt=1 после контакта
    assert h.coreg_separation == pytest.approx(0.005)
    assert h.coreg_proximity == pytest.approx(math.exp(-0.010))

    # on_separation отключает канал; контакт на неактивном запрещён
    mgr.on_separation("alice")
    with pytest.raises(ValueError):
        mgr.on_contact("alice")
    mgr.reactivate("alice")
    mgr.on_contact("alice")                 # после reactivate контакт снова работает


def test_on_breach_reduces_trust(genome):
    """Breach уменьшает trust на penalty_on_breach и растит breach_count."""
    mgr = _manager(genome)
    mgr.register_caregiver("alice", 0.8)
    assert mgr._channels["alice"].trust == pytest.approx(0.8)
    mgr.on_breach("alice")
    assert mgr._channels["alice"].trust == pytest.approx(0.65)   # 0.8 - 0.15
    assert mgr._channels["alice"].breach_count == pytest.approx(1.0)


def test_update_accumulates_separation_over_time(genome):
    """Без контакта separation растёт линейно: 0.005·dt."""
    mgr = _manager(genome)
    mgr.register_caregiver("alice", 0.8)
    h = mgr.update(StateVector(), 1000.0)   # dt=0
    assert h.coreg_separation == 0.0
    h = mgr.update(h, 1030.0)               # dt=30 → 0.15
    assert h.coreg_separation == pytest.approx(0.15)
    h = mgr.update(h, 1100.0)               # +dt=70 → 0.50
    assert h.coreg_separation == pytest.approx(0.50)


def test_update_decays_proximity_over_time(genome):
    """Без контакта proximity падает экспоненциально: exp(-0.010·dt)."""
    mgr = _manager(genome)
    mgr.register_caregiver("alice", 0.8)
    h = mgr.update(StateVector(), 1000.0)   # dt=0 → 1.0
    assert h.coreg_proximity == pytest.approx(1.0)
    h = mgr.update(h, 1030.0)               # dt=30 → exp(-0.3)
    assert h.coreg_proximity == pytest.approx(math.exp(-0.3))
    assert h.coreg_proximity < 1.0


def test_needs_repair_when_all_separated(genome):
    """Все caregivers далеко (sep > threshold) → needs_repair True."""
    mgr = _manager(genome)
    mgr.register_caregiver("alice", 0.8)
    mgr.register_caregiver("bob", 0.6)
    h = mgr.update(StateVector(), 1000.0)
    h = mgr.update(h, 1200.0)               # dt=200 → separation 1.0
    assert mgr.needs_repair(h) is True


def test_needs_repair_false_when_one_nearby(genome):
    """Хотя бы один caregiver рядом → needs_repair False (min по каналам)."""
    mgr = _manager(genome)
    mgr.register_caregiver("alice", 0.8)
    mgr.register_caregiver("bob", 0.6)
    h = mgr.update(StateVector(), 1000.0)
    h = mgr.update(h, 1200.0)               # оба далеко
    assert mgr.needs_repair(h) is True
    mgr.on_contact("alice")                 # alice вернулась
    h = mgr.update(h, 1201.0)               # alice sep≈0.005, bob sep=1.0
    assert mgr.needs_repair(h) is False


def test_advance_internalization_monotonic(genome):
    """I не убывает; aggregate в h = mean(_I) (update не растит I сам по себе)."""
    mgr = _manager(genome)
    values = [mgr.advance_internalization("sigma_user", 0.5, tick=10) for _ in range(5)]
    assert all(b >= a for a, b in zip(values, values[1:]))
    assert values[-1] > 0.0
    h = mgr.update(StateVector(), 1000.0)
    expected = sum(mgr._internalization.values()) / len(mgr._internalization)
    assert h.coreg_internalization == pytest.approx(expected)


def test_advance_internalization_respects_plasticity_window(genome):
    """В окне пластичности (tick<5000) eta ×2, вне окна — ×1."""
    inside = _manager(genome)
    inside.advance_internalization("sigma_user", 1.0, tick=100)    # 0.010·2.0·1.0
    outside = _manager(genome)
    outside.advance_internalization("sigma_user", 1.0, tick=6000)  # 0.010·1.0·1.0
    assert inside.internalization("sigma_user") == pytest.approx(0.020)
    assert outside.internalization("sigma_user") == pytest.approx(0.010)
    assert inside.internalization("sigma_user") > outside.internalization("sigma_user")


def test_regulatory_support_formula(genome):
    """support = initial_support + (target - initial)·I (§8.6, с initial_support)."""
    mgr = _manager(genome)
    # I=0 → initial_support
    assert mgr.regulatory_support("sigma_user") == pytest.approx(0.90)
    assert mgr.regulatory_support("sigma_self") == pytest.approx(0.80)
    assert mgr.regulatory_support("sigma_world") == pytest.approx(0.85)
    # После шага I: support = initial + (target - initial)·I
    mgr.advance_internalization("sigma_user", 1.0, tick=100)      # I = 0.020
    i_val = mgr.internalization("sigma_user")
    expected = 0.90 + (0.20 - 0.90) * i_val
    assert mgr.regulatory_support("sigma_user") == pytest.approx(expected)
    assert mgr.regulatory_support("sigma_user") < 0.90
    # Насыщение до I→1 → support → target
    sat = _manager(genome)
    for _ in range(1000):
        sat.advance_internalization("sigma_user", 1.0, tick=6000)
    assert sat.internalization("sigma_user") == pytest.approx(1.0)
    assert sat.regulatory_support("sigma_user") == pytest.approx(0.20)


def test_repair_action_returns_query_user(genome):
    """repair_action → QUERY_USER; confidence растёт с сепарацией; каналы в parameters."""
    mgr = _manager(genome)
    mgr.register_caregiver("alice", 0.8)
    h = mgr.update(StateVector(), 1000.0)
    h = mgr.update(h, 1200.0)               # separation 1.0
    action = mgr.repair_action()
    assert action.action_type == Action.QUERY_USER
    assert action.source == "coregulation"
    assert action.reasoning == "separation high"
    assert action.parameters["reason"] == "repair"
    assert "alice" in action.parameters["channel_ids"]
    assert action.confidence == pytest.approx(1.0)    # sep 1.0 ≥ threshold 0.5
