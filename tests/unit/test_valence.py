"""
tests/unit/test_valence.py

Unit tests for the Phase 0.7 valence computer, DB-free.

8 tests cover §5: neutral/negative/positive by delta-F, Tier 0 override,
band-entry bonus, label deadzone, and replay priority (age decay + surprise
scaling).
"""

import pytest

from homeostatic_core.genome_registry import GenomeRegistry
from homeostatic_core.types import Valence, ValenceLabel
from homeostatic_core.valence import ValenceComputer


@pytest.fixture(scope="module")
def genome():
    """Геном ядра из YAML (без живой БД)."""
    registry = GenomeRegistry()
    registry.load_yaml()
    return registry


@pytest.fixture(scope="module")
def computer(genome):
    return ValenceComputer(genome)


def test_valence_neutral_when_F_unchanged(computer):
    """F и margin не изменились → raw=0 → neutral, scalar=0."""
    v = computer.compute(0.0, 0.0, 0.5, 0.5, False, False)
    assert v.scalar == pytest.approx(0.0)
    assert v.label == ValenceLabel.NEUTRAL


def test_valence_negative_when_F_rises(computer):
    """Свободная энергия выросла → отрицательная валентность."""
    v = computer.compute(0.0, 1.0, 0.5, 0.5, False, False)
    assert v.scalar < 0.0
    assert v.label == ValenceLabel.NEGATIVE


def test_valence_positive_when_F_falls(computer):
    """Свободная энергия упала → положительная валентность."""
    v = computer.compute(1.0, 0.0, 0.5, 0.5, False, False)
    assert v.scalar > 0.0
    assert v.label == ValenceLabel.POSITIVE


def test_valence_override_on_violation(computer):
    """Нарушение Tier 0 форсирует v_raw = -1 (override), независимо от F."""
    v = computer.compute(0.0, 0.0, 0.5, 0.5, True, False)
    assert v.scalar == pytest.approx(-1.0)
    assert v.label == ValenceLabel.NEGATIVE


def test_valence_band_entry_bonus(computer):
    """Вход переменной в полосу добавляет +0.2 → neutral становится positive."""
    v = computer.compute(0.0, 0.0, 0.5, 0.5, False, True)
    assert v.scalar == pytest.approx(0.2)
    assert v.label == ValenceLabel.POSITIVE  # 0.2 > deadzone 0.1


def test_valence_label_thresholds(computer):
    """Пороги метки по deadzone=0.1: внутри — neutral, снаружи — sign."""
    neutral = computer.compute(0.0, 0.0, 0.5, 0.51, False, False)   # raw ≈ +0.05
    positive = computer.compute(0.0, 0.0, 0.5, 0.55, False, False)  # raw ≈ +0.23
    negative = computer.compute(0.0, 0.05, 0.5, 0.5, False, False)  # raw ≈ -0.24
    assert neutral.label == ValenceLabel.NEUTRAL
    assert positive.label == ValenceLabel.POSITIVE
    assert negative.label == ValenceLabel.NEGATIVE


def test_replay_priority_decays_with_age(computer):
    """0.5^(age/half_life): при age=half_life=1000 приоритет вдвое ниже."""
    v = Valence(scalar=0.8, label=ValenceLabel.POSITIVE)
    young = computer.replay_priority(v, age_ticks=0, surprise=0.0)
    old = computer.replay_priority(v, age_ticks=1000, surprise=0.0)
    assert young == pytest.approx(0.8)
    assert old == pytest.approx(0.4)
    assert young > old


def test_replay_priority_scales_with_surprise(computer):
    """(1 + surprise): surprise=1 удваивает приоритет."""
    v = Valence(scalar=0.5, label=ValenceLabel.POSITIVE)
    low = computer.replay_priority(v, age_ticks=0, surprise=0.0)
    high = computer.replay_priority(v, age_ticks=0, surprise=1.0)
    assert low == pytest.approx(0.5)
    assert high == pytest.approx(1.0)
    assert high > low
