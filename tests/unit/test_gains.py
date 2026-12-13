"""
tests/unit/test_gains.py

Unit tests for the Phase 0.7 gain system (GainSystem / GainStats), DB-free.

The genome is loaded once from configs/genome.yaml (no live PostgreSQL).
23 tests cover the §4.2 targets (including the mandatory +1 on g1 and g2,
the action_precision_stays_at_one guard and the positive-reinforcement term
b1·avg_delta_plus), the §4.3 application points (observation weight, action
threshold division, learning-rate arousal spike, fast interval, epsilon,
twitch count) and clipping in step().
"""

import pytest

from homeostatic_core.gains import GainStats, GainSystem
from homeostatic_core.genome_registry import GenomeRegistry
from homeostatic_core.types import GainVector, StateVector


@pytest.fixture(scope="module")
def genome():
    """Геном ядра из YAML (без живой БД)."""
    registry = GenomeRegistry()
    registry.load_yaml()
    return registry


# ---------------------------------------------------------------------------
# Состав вектора усилений
# ---------------------------------------------------------------------------
def test_seven_gains_present(genome):
    """В системе ровно семь усилений, совпадающих с GainVector."""
    system = GainSystem(genome)
    gains = system.get_all().to_dict()
    assert set(gains) == set(GainVector.field_names())
    assert len(gains) == 7


# ---------------------------------------------------------------------------
# threat_gain (g5): формула с knee (§4.2)
# ---------------------------------------------------------------------------
def test_threat_zero_at_normal_load(genome):
    """max_intero < knee, margin=1, sep=0 → g5_target = 0."""
    system = GainSystem(genome)
    h = StateVector(intero_cpu_temp=0.35)
    targets = system.compute_targets(h, 0.0, 0.0, GainStats())
    assert targets.threat_gain == pytest.approx(0.0)


def test_threat_rises_above_knee(genome):
    """max_intero=0.9 > knee=0.8 → intero-член 0.5, g5_target > 0."""
    system = GainSystem(genome)
    h = StateVector(intero_cpu_temp=0.9)
    targets = system.compute_targets(h, 0.0, 0.0, GainStats())
    assert targets.threat_gain == pytest.approx(0.5)
    assert targets.threat_gain > 0.0


def test_threat_intero_term_alone(genome):
    """margin=1 и sep=0 изолируют intero-член: e1·0.5 = 0.5."""
    system = GainSystem(genome)
    h = StateVector(intero_cpu_temp=0.9, viability_margin=1.0, coreg_separation=0.0)
    targets = system.compute_targets(h, 0.0, 0.0, GainStats())
    assert targets.threat_gain == pytest.approx(0.5)


def test_threat_saturates_at_danger(genome):
    """max_intero=1 и margin=0 → 1.0 + 0.8 = 1.8 → clip до 1.0."""
    system = GainSystem(genome)
    h = StateVector(intero_cpu_temp=1.0, viability_margin=0.0)
    targets = system.compute_targets(h, 0.0, 0.0, GainStats())
    assert targets.threat_gain == pytest.approx(1.0)


def test_threat_zero_at_knee(genome):
    """max_intero = knee ровно → intero-член 0, margin=1 → g5_target = 0."""
    system = GainSystem(genome)
    h = StateVector(intero_cpu_temp=0.8, viability_margin=1.0)
    targets = system.compute_targets(h, 0.0, 0.0, GainStats())
    assert targets.threat_gain == pytest.approx(0.0)


# ---------------------------------------------------------------------------
# sensory_precision (g1): +1 + a1·avg_sigma − a2·S_t (§4.2)
# ---------------------------------------------------------------------------
def test_sensory_precision_rises_with_expected_uncertainty(genome):
    """avg_sigma=0.9, S_t=0 → 1 + 0.8·0.9 = 1.72 (> 1)."""
    system = GainSystem(genome)
    h = StateVector(sigma_self=0.9, sigma_user=0.9, sigma_world=0.9)
    targets = system.compute_targets(h, 0.0, 0.0, GainStats())
    assert targets.sensory_precision == pytest.approx(1.72)
    assert targets.sensory_precision > 1.0


# ---------------------------------------------------------------------------
# arousal_gain (g3): спайк при неожиданности и быстрое затухание (§4.2)
# ---------------------------------------------------------------------------
def test_arousal_spikes_on_surprise(genome):
    """S_t=0.5 ≥ S_ref=0.3 → c1·min(1, 0.5/0.3) = 1.0."""
    system = GainSystem(genome)
    targets = system.compute_targets(StateVector(), 0.5, 0.0, GainStats())
    assert targets.arousal_gain == pytest.approx(1.0)


def test_arousal_decays_fast(genome):
    """S_t=0 → arousal target = 0 (tau=2 быстро возвращает g3 вниз)."""
    system = GainSystem(genome)
    targets = system.compute_targets(StateVector(), 0.0, 0.0, GainStats())
    assert targets.arousal_gain == pytest.approx(0.0)


# ---------------------------------------------------------------------------
# step(): обновление и клип
# ---------------------------------------------------------------------------
def test_threat_rises_slowly(genome):
    """При постоянной опасности g5 растёт постепенно (tau=100), не прыжком."""
    system = GainSystem(genome)
    h = StateVector(intero_cpu_temp=1.0, viability_margin=0.0)
    after1 = system.step(h, 0.0, 0.0, GainStats())
    # 0 + (1.0 - 0)/100 = 0.01
    assert after1.threat_gain == pytest.approx(0.01)
    assert after1.threat_gain < 1.0
    after2 = system.step(h, 0.0, 0.0, GainStats())
    assert after2.threat_gain > after1.threat_gain
    assert after2.threat_gain < 1.0


def test_affiliation_buffers_threat(genome):
    """Высокий g6 гасит e3-член: при sep=0.5 g5_target ниже, чем при низком g6."""
    h = StateVector(intero_cpu_temp=0.8, viability_margin=1.0, coreg_separation=0.5)
    low = GainSystem(genome, initial_gains=GainVector(affiliation_gain=0.0))
    high = GainSystem(genome, initial_gains=GainVector(affiliation_gain=1.0))
    t_low = low.compute_targets(h, 0.0, 0.0, GainStats()).threat_gain
    t_high = high.compute_targets(h, 0.0, 0.0, GainStats()).threat_gain
    assert t_low == pytest.approx(0.3)   # e3·0.5·(1-0)
    assert t_high == pytest.approx(0.0)  # e3·0.5·(1-1)
    assert t_high < t_low


# ---------------------------------------------------------------------------
# action_precision (g2) и exploration_gain (g7)
# ---------------------------------------------------------------------------
def test_exploration_zero_when_threat_high(genome):
    """При g5 ≥ threat_gate=0.5 индикатор 0 → g7_target = 0."""
    system = GainSystem(genome, initial_gains=GainVector(threat_gain=0.6))
    targets = system.compute_targets(StateVector(), 0.0, 0.0, GainStats())
    assert targets.exploration_gain == pytest.approx(0.0)


def test_action_precision_drops_with_threat(genome):
    """g5=1 → g2_target = 1 - 0.7 = 0.3."""
    system = GainSystem(genome, initial_gains=GainVector(threat_gain=1.0))
    targets = system.compute_targets(StateVector(), 0.0, 0.0, GainStats())
    assert targets.action_precision == pytest.approx(0.3)


def test_action_precision_stays_at_one_without_threat(genome):
    """БЕЗ +1 g2 ушёл бы в 0 и система перестала бы действовать.

    g5=0, avg_delta_plus=0, r_policy=0 → g2_target РОВНО 1.0.
    """
    system = GainSystem(genome, initial_gains=GainVector(threat_gain=0.0))
    targets = system.compute_targets(StateVector(), 0.0, 0.0, GainStats())
    assert targets.action_precision == pytest.approx(1.0)


def test_action_precision_rises_with_positive_reinforcement(genome):
    """avg_delta_plus>0 РАСТИТ g2_target (b1·avg_delta_plus), а не только g5 снижает.

    Положительное подкрепление: успех (δ⁺) должен поднимать action_precision.
    При g5=0, avg_delta_plus=0.5 → g2_target = 1 + 1.2·0.5 = 1.6.
    """
    system = GainSystem(genome, initial_gains=GainVector(threat_gain=0.0))
    base = system.compute_targets(StateVector(), 0.0, 0.0, GainStats())
    reinforced = system.compute_targets(
        StateVector(), 0.0, 0.0, GainStats(avg_delta_plus=0.5)
    )
    assert base.action_precision == pytest.approx(1.0)
    assert reinforced.action_precision == pytest.approx(1.6)
    assert reinforced.action_precision > base.action_precision


def test_inhibition_rises_in_stability(genome):
    """T_stable>0 увеличивает g4_target (d2·t_stable)."""
    system = GainSystem(genome, initial_gains=GainVector(arousal_gain=0.2))
    base = system.compute_targets(StateVector(), 0.0, 0.0, GainStats(t_stable=0.0))
    stable = system.compute_targets(StateVector(), 0.0, 0.0, GainStats(t_stable=1.0))
    # base = 0.6·(1-0.2) + 0.4·0 = 0.48 ; stable = 0.48 + 0.4 = 0.88
    assert base.inhibition_gain == pytest.approx(0.48)
    assert stable.inhibition_gain == pytest.approx(0.88)
    assert stable.inhibition_gain > base.inhibition_gain


def test_all_gains_clipped_to_bounds(genome):
    """Результат step() (не compute_targets!) лежит в [min, max] генома.

    Крайние входы гонят цели за границы; клип обязан сработать в step().
    """
    system = GainSystem(genome)
    h = StateVector(
        intero_cpu_temp=1.0,
        viability_margin=0.0,
        sigma_self=0.9,
        sigma_user=0.9,
        sigma_world=0.9,
    )
    stats = GainStats(avg_delta_plus=100.0, r_policy=100.0)
    gains = system.step(h, 1000.0, 0.0, stats)
    for name in GainVector.field_names():
        spec = genome.get_gain_spec(name)
        assert spec.min_val <= getattr(gains, name) <= spec.max_val


# ---------------------------------------------------------------------------
# Точки применения (§4.3)
# ---------------------------------------------------------------------------
def test_apply_to_observation(genome):
    """α_eff = α_0 · g1 · w_source."""
    system = GainSystem(genome, initial_gains=GainVector(sensory_precision=2.0))
    assert system.apply_to_observation(0.3, 1.0) == pytest.approx(0.6)
    assert system.apply_to_observation(0.3, 0.5) == pytest.approx(0.3)


def test_apply_to_learning_rate_arousal_spike(genome):
    """η = η_0·g2; при g3>0.7 удваивается, при g3≤0.7 — нет."""
    spike = GainSystem(
        genome, initial_gains=GainVector(action_precision=1.0, arousal_gain=0.8)
    )
    calm = GainSystem(
        genome, initial_gains=GainVector(action_precision=1.0, arousal_gain=0.5)
    )
    assert spike.apply_to_learning_rate(0.1) == pytest.approx(0.2)   # ×2
    assert calm.apply_to_learning_rate(0.1) == pytest.approx(0.1)    # без удвоения


def test_apply_to_action_threshold_divides(genome):
    """θ_act = θ_0 / g2 — ДЕЛЕНИЕ, а не умножение (иначе смысл перевёрнут)."""
    system = GainSystem(genome, initial_gains=GainVector(action_precision=2.0))
    # 0.6 / 2.0 = 0.3 (деление), а не 0.6 * 2.0 = 1.2 (умножение).
    assert system.apply_to_action_threshold(0.6) == pytest.approx(0.3)


def test_fast_interval_from_mode_only(genome):
    """fast_interval = base/multiplier; arousal_gain на частоту не влияет."""
    system = GainSystem(genome)
    assert system.get_fast_interval(200.0, 3.0) == pytest.approx(200.0 / 3.0)
    assert system.get_fast_interval(200.0, 0.2) == pytest.approx(1000.0)
    hot = GainSystem(genome, initial_gains=GainVector(arousal_gain=1.0))
    assert hot.get_fast_interval(200.0, 3.0) == pytest.approx(200.0 / 3.0)


def test_epsilon_equals_exploration_gain(genome):
    """ε = g7."""
    system = GainSystem(genome, initial_gains=GainVector(exploration_gain=0.2))
    assert system.get_epsilon() == pytest.approx(0.2)


def test_twitch_count_scales(genome):
    """n_twitch = floor(base · g7)."""
    low = GainSystem(genome, initial_gains=GainVector(exploration_gain=0.1))
    high = GainSystem(genome, initial_gains=GainVector(exploration_gain=0.3))
    assert low.get_twitch_count(20) == 2    # floor(20·0.1)
    assert high.get_twitch_count(20) == 6   # floor(20·0.3)
