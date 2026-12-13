"""
tests/unit/test_heuristic_transition.py

Unit tests for the Phase 0.9a HeuristicTransition, DB-free.

Covers all six active actions (WAIT, QUERY_USER, SELF_PROBE, SAFE_PROBE,
CALL_MODEL, CALL_INTERNET), the reserved REFUSE (ValueError), the immutability
of the input vector, the F-scaling of WAIT (three points + saturation at
f_saturation) and the fact that F only affects WAIT.
"""

import pytest

from homeostatic_core.genome_registry import GenomeRegistry
from homeostatic_core.predictor import HeuristicTransition
from homeostatic_core.types import ACTIVE_ACTIONS, Action, StateVector


@pytest.fixture(scope="module")
def genome():
    registry = GenomeRegistry()
    registry.load_yaml()
    return registry


@pytest.fixture()
def heuristic():
    return HeuristicTransition()


def test_predict_wait_accumulates_sleep_pressure_and_budget(genome, heuristic):
    """WAIT при F=0: sleep_pressure += kappa_accum, budget уменьшается."""
    h = StateVector()
    kappa = float(genome.get_endogenous_params()["kappa_accum"])
    out = heuristic.predict(h, Action.WAIT, genome, F=0.0)
    assert out.sleep_pressure == pytest.approx(h.sleep_pressure + kappa)
    assert out.budget_margin < h.budget_margin


def test_predict_wait_scales_with_F(genome, heuristic):
    """WAIT накапливает sleep_pressure по min(F, f_saturation): 3 точки + сатурация."""
    h = StateVector()
    params = genome.get_endogenous_params()
    kappa = float(params["kappa_accum"])
    f_sat = float(params["f_saturation"])

    def delta(F):
        return heuristic.predict(h, Action.WAIT, genome, F=F).sleep_pressure - h.sleep_pressure

    d0, d1, d3 = delta(0.0), delta(1.0), delta(3.0)
    assert d0 == pytest.approx(kappa * (1.0 + 0.0))
    assert d1 == pytest.approx(kappa * (1.0 + 1.0))
    # F=3.0 > f_sat=2.5 → min(3.0, 2.5) = 2.5 (сатурация, а не 3.0).
    assert d3 == pytest.approx(kappa * (1.0 + f_sat))
    assert d0 < d1 < d3


def test_F_only_affects_WAIT(genome, heuristic):
    """F входит только в ветку WAIT: для QUERY_USER F игнорируется."""
    h = StateVector()
    a = heuristic.predict(h, Action.QUERY_USER, genome, F=0.0)
    b = heuristic.predict(h, Action.QUERY_USER, genome, F=3.0)
    assert a == b


def test_predict_query_user_reduces_sigma_user_and_resets_separation(genome, heuristic):
    """QUERY_USER снижает sigma_user по support (§8.6) и обнуляет separation."""
    h = StateVector(coreg_separation=0.4, coreg_internalization=0.0)
    support = float(genome.get_internalization("sigma_user")["initial_support"])  # I=0
    out = heuristic.predict(h, Action.QUERY_USER, genome)
    assert out.sigma_user == pytest.approx(h.sigma_user - 0.15 * support)
    assert out.coreg_separation == 0.0


@pytest.mark.parametrize(
    "action, d_self, d_meta",
    [
        (Action.SELF_PROBE, 0.05, 0.03),
        (Action.SAFE_PROBE, 0.02, 0.0),
    ],
)
def test_predict_probe_actions(genome, heuristic, action, d_self, d_meta):
    """SELF_PROBE/SAFE_PROBE: эффект sigma_self масштабируется support(sigma_self).

    При I=0 (h.coreg_internalization=0) fallback-support = initial_support
    (0.80 для sigma_self), поэтому снижение = d_self·0.80. Эффект sigma_meta
    НЕ масштабируется (у sigma_meta нет переменной интернализации).
    """
    h = StateVector(sigma_self=0.5, sigma_meta=0.5)
    support_self = float(genome.get_internalization("sigma_self")["initial_support"])
    out = heuristic.predict(h, action, genome)
    assert out.sigma_self == pytest.approx(h.sigma_self - d_self * support_self)
    assert out.sigma_meta == pytest.approx(h.sigma_meta - d_meta)


@pytest.mark.parametrize(
    "action, d_world, d_budget",
    [
        (Action.CALL_MODEL, 0.10, 0.05),
        (Action.CALL_INTERNET, 0.12, 0.02),
    ],
)
def test_predict_call_actions(genome, heuristic, action, d_world, d_budget):
    """CALL_MODEL/CALL_INTERNET: sigma_world-эффект масштабируется support(sigma_world).

    При I=0 fallback-support = initial_support (0.85 для sigma_world), поэтому
    снижение = d_world·0.85. Бюджет тратится по фиксированной стоимости.
    """
    h = StateVector(sigma_world=0.5, budget_margin=1.0)
    support_world = float(genome.get_internalization("sigma_world")["initial_support"])
    out = heuristic.predict(h, action, genome)
    assert out.sigma_world == pytest.approx(h.sigma_world - d_world * support_world)
    assert out.budget_margin == pytest.approx(h.budget_margin - d_budget)


def test_predict_uses_per_variable_support_callable(genome, heuristic):
    """Переданный support-callable (пер-переменный) применяется к зондам.

    support(sigma_self)=0.5 вдвое ниже initial 0.80 → эффект SELF_PROBE вдвое
    меньше, чем при fallback по агрегату.
    """
    h = StateVector(sigma_self=0.5, sigma_meta=0.5, coreg_internalization=0.0)
    out = heuristic.predict(h, Action.SELF_PROBE, genome, support=lambda variable: 0.5)
    assert out.sigma_self == pytest.approx(h.sigma_self - 0.05 * 0.5)
    # sigma_meta не масштабируется support.
    assert out.sigma_meta == pytest.approx(h.sigma_meta - 0.03)


def test_predict_effect_shrinks_as_internalization_grows(genome, heuristic):
    """С ростом I поддержка падает → эффект зонда уменьшается (§8.6).

    fallback-support считается по агрегату h.coreg_internalization: при I=0 это
    initial_support, при I=1 — target_support. Поэтому эффект SELF_PROBE на
    sigma_self строго меньше при полной интернализации.
    """
    target_self = float(genome.get_internalization("sigma_self")["target_support"])
    h_low = StateVector(sigma_self=0.9, coreg_internalization=0.0)
    h_high = StateVector(sigma_self=0.9, coreg_internalization=1.0)
    delta_low = h_low.sigma_self - heuristic.predict(
        h_low, Action.SELF_PROBE, genome
    ).sigma_self
    delta_high = h_high.sigma_self - heuristic.predict(
        h_high, Action.SELF_PROBE, genome
    ).sigma_self
    assert delta_high < delta_low
    assert delta_high == pytest.approx(0.05 * target_self)


def test_predict_refuse_raises(genome, heuristic):
    """REFUSE зарезервирован за щитом → ValueError."""
    with pytest.raises(ValueError):
        heuristic.predict(StateVector(), Action.REFUSE, genome)


def test_predict_returns_new_vector(genome, heuristic):
    """predict не мутирует вход: возвращается новый экземпляр со сдвинутыми полями."""
    h = StateVector(sigma_world=0.5)
    out = heuristic.predict(h, Action.CALL_MODEL, genome)
    assert out is not h
    assert h.sigma_world == 0.5            # исходный не изменился
    assert out.sigma_world < 0.5


def test_predict_covers_all_active_actions(genome, heuristic):
    """Все шесть ACTIVE_ACTIONS предсказываются без исключений."""
    h = StateVector()
    for action in ACTIVE_ACTIONS:
        out = heuristic.predict(h, action, genome)
        assert isinstance(out, StateVector)
