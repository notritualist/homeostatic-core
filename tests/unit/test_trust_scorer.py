"""
tests/unit/test_trust_scorer.py

Unit tests for the Phase 0.9a per-query-type TrustScorer, DB-free.

Six tests cover the per-query-type weights (§8.5: w^q is indexed by query type,
not a single number), independent update of user and model, the discrete
agreement (1[o_hat == o]), the continuous agreement
(1 - min(1, |o_hat - o| / pe_epsilon)), convergence on continuous outcomes and
clipping to [theta_min, 1.0].
"""

import pytest

from homeostatic_core.genome_registry import GenomeRegistry
from homeostatic_core.trust_scorer import TrustScorer


@pytest.fixture(scope="module")
def genome():
    registry = GenomeRegistry()
    registry.load_yaml()
    return registry


def test_initial_weights_per_query_type(genome):
    """Четыре независимых веса, начальные значения из генома (§8.5)."""
    scorer = TrustScorer(genome)
    params = genome.get_trust_params()
    assert scorer.get("user") == pytest.approx(params["initial_user"])
    assert scorer.get("internet") == pytest.approx(params["initial_internet"])
    assert scorer.get("model") == pytest.approx(params["initial_model"])
    assert scorer.get("self_probe") == pytest.approx(params["initial_self_probe"])


def test_trust_per_query_type(genome):
    """user и model обновляются независимо: ошибка модели не трогает user."""
    scorer = TrustScorer(genome)
    user_before = scorer.get("user")
    model_before = scorer.get("model")
    scorer.update("model", predicted=1, observed=0)   # рассогласование модели
    assert scorer.get("model") < model_before
    assert scorer.get("user") == pytest.approx(user_before)  # user не изменился


def test_discrete_agreement_raises_trust(genome):
    """Дискретное согласие (ô == o) поднимает вес к 1.0."""
    scorer = TrustScorer(genome)
    before = scorer.get("internet")
    after = scorer.update("internet", predicted="yes", observed="yes")
    assert after > before
    assert scorer.agreement("yes", "yes") == 1.0
    assert scorer.agreement("yes", "no") == 0.0


def test_discrete_mismatch_lowers_trust_with_floor(genome):
    """Рассогласование снижает вес, но не ниже theta_min."""
    scorer = TrustScorer(genome)
    theta_min = float(genome.get_trust_params()["theta_min"])
    for _ in range(100):
        scorer.update("user", predicted="a", observed="b")
    assert scorer.get("user") == pytest.approx(theta_min)


def test_trust_converges_on_continuous(genome):
    """Непрерывное согласие (малая ошибка) сдвигает вес к согласию 0.5."""
    scorer = TrustScorer(genome)
    eps = float(genome.get_trust_params()["pe_epsilon"])
    for _ in range(200):
        scorer.update("model", predicted=0.50, observed=0.50 + eps / 2, continuous=True)
    # |ô - o| = eps/2 → согласие = 1 - 0.5 = 0.5, вес сходится к 0.5.
    assert scorer.get("model") == pytest.approx(0.5, abs=1e-6)


def test_weights_clipped_to_bounds(genome):
    """Вес не выходит за [theta_min, 1.0]."""
    scorer = TrustScorer(genome)
    theta_min = float(genome.get_trust_params()["theta_min"])
    for _ in range(100):
        scorer.update("self_probe", predicted=1, observed=1)
    assert scorer.get("self_probe") <= 1.0
    for _ in range(200):
        scorer.update("self_probe", predicted=1, observed=0)
    assert scorer.get("self_probe") >= theta_min
