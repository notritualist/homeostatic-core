"""
tests/unit/test_controller.py

Unit tests for the Phase 0.9b RuleController, DB-free.

Seventeen tests cover: free energy F (§8.1 priority weights, in-band zero),
argmin G(a) choice (QUERY_USER on high sigma_user, WAIT in band, contact repair
via the affiliation term, PROTECTION candidate restriction), the ε-greedy
exploration branch (g7), REFUSE never becoming a candidate, the PE-user /
PE-world computation from external outcomes (§8.9), the phase-0.9b PE_world
bonus that prefers CALL_MODEL over QUERY_USER, the shared HeuristicTransition
with the shield (principle #29), the C(a) cost ordering between all six active
actions, the one-tick contract of tick(), and positive reinforcement (a drop in
F raises action_precision through avg_delta_plus).
"""

import pytest

from homeostatic_core.controller import RuleController
from homeostatic_core.coregulation import CoregulationManager
from homeostatic_core.gains import GainSystem
from homeostatic_core.genome_registry import GenomeRegistry
from homeostatic_core.modes import ModeSystem
from homeostatic_core.predictor import HeuristicTransition
from homeostatic_core.trust_scorer import TrustScorer
from homeostatic_core.types import (
    ACTIVE_ACTIONS,
    Action,
    CoreAction,
    GainVector,
    Mode,
    PredictionError,
    StateVector,
)
from homeostatic_core.viability_shield import ViabilityShield


@pytest.fixture(scope="module")
def genome():
    registry = GenomeRegistry()
    registry.load_yaml()
    return registry


def _in_band_state(**overrides) -> StateVector:
    """Вектор, где ВСЕ сетпоинты и интеро-поля находятся в полосе (F=0).

    Дефолтный StateVector держит sigma_* вне полосы (высокая стартовая
    неопределённость → F>0), поэтому тестам нужен явный «спокойный» базис,
    в котором меняется только интересующее поле через ``overrides``.
    """
    base = dict(
        sigma_self=0.35,
        sigma_user=0.35,
        sigma_world=0.35,
        kappa_calibration=0.05,
        chi_contradictions=0.10,
        sigma_meta=0.45,
        budget_margin=0.80,
        sleep_pressure=0.20,
        viability_margin=0.90,
        coreg_proximity=0.80,
        coreg_trust=0.80,
        coreg_separation=0.10,
        coreg_internalization=0.0,
        proprio_ownership_error=0.10,
        proprio_agency_confidence=0.80,
    )
    base.update(overrides)
    return StateVector(**base)


def _make_controller(genome, coreg=None, trust=None, heuristic=None) -> RuleController:
    """Собирает контроллер с реальными (но дешёвыми) зависимостями."""
    return RuleController(
        genome=genome,
        gains=GainSystem(genome),
        modes=ModeSystem(genome),
        coreg=coreg if coreg is not None else CoregulationManager(genome=genome),
        trust=trust if trust is not None else TrustScorer(genome),
        heuristic=heuristic if heuristic is not None else HeuristicTransition(),
    )


# ----------------------------------------------------------------------
# Свободная энергия F (§8.1)
# ----------------------------------------------------------------------
def test_F_zero_when_all_in_band(genome):
    """В полосе (и интеро ≤ 0.5) свободная энергия ровно 0."""
    controller = _make_controller(genome)
    assert controller.compute_F(_in_band_state(), GainVector()) == pytest.approx(0.0)


def test_F_nonzero_on_default_state(genome):
    """Дефолтный h — «младенец в неопределённости»: F>0 (эпистемические вне полос).

    Документирует исходную точку до обучения: sigma_self/user/world/meta стартуют
    вне полос, поэтому F≈0.23>0 и режим EXPLORATION. Это НЕ баг — стартовая
    неопределённость, которую снижают действия (эфферентное замыкание §8.3).
    """
    controller = _make_controller(genome)
    f_default = controller.compute_F(StateVector(), GainVector())
    assert f_default > 0.0
    # Σ ρ по четырём sigma при весе epistemic=1.0: 0.09+0.09+0.01+0.04 = 0.23.
    assert f_default == pytest.approx(0.23)


def test_F_respects_priority_weights(genome):
    """Вес группы важнее величины ρ: resource(100) бьёт proprioception(1)."""
    controller = _make_controller(genome)
    g = GainVector()
    f_resource = controller.compute_F(_in_band_state(budget_margin=0.10), g)
    f_proprio = controller.compute_F(_in_band_state(proprio_ownership_error=0.50), g)
    assert f_resource == pytest.approx(100.0 * (0.15 - 0.10) ** 2)
    assert f_proprio == pytest.approx(1.0 * (0.50 - 0.30) ** 2)
    # Меньшая ρ с большим весом даёт больший вклад, чем большая ρ с малым весом.
    assert f_resource > f_proprio


# ----------------------------------------------------------------------
# Выбор действия: argmin G(a) (§8.2)
# ----------------------------------------------------------------------
def test_choose_query_user_on_high_sigma_user(genome):
    """Высокая неопределённость о пользователе → QUERY_USER снижает F сильнее."""
    controller = _make_controller(genome)
    h = _in_band_state(sigma_user=0.90)
    g = GainVector(exploration_gain=0.0)  # чисто greedy
    action = controller.choose(h, g, Mode.PROTECTION)
    assert action.action_type == Action.QUERY_USER


def test_choose_wait_when_in_band(genome):
    """Всё в полосе → выгоднее всего WAIT (самое дешёвое, F не растёт)."""
    controller = _make_controller(genome)
    h = _in_band_state(coreg_separation=0.0)
    g = GainVector(exploration_gain=0.0)
    action = controller.choose(h, g, Mode.STABILITY)
    assert action.action_type == Action.WAIT


def test_choose_contact_repair_on_separation(genome):
    """Высокая сепарация → QUERY_USER через G-член −λ_a·g6·sep·1[query].

    Каналов нет → coreg.needs_repair=False → срабатывает именно G-член, а НЕ
    repair-override (поэтому source == "controller").
    """
    controller = _make_controller(genome)
    h = _in_band_state(coreg_separation=0.49)  # в полосе [0,0.5], но высокая
    g = GainVector(exploration_gain=0.0)
    action = controller.choose(h, g, Mode.EXPLORATION)
    assert action.action_type == Action.QUERY_USER
    assert action.source == "controller"  # не override


def test_choose_repair_override(genome):
    """Реально отделённый caregiver → repair-override (source == "coregulation")."""
    coreg = CoregulationManager(genome=genome)
    coreg.register_caregiver("cg1")
    coreg.update(StateVector(), now_ts=0.0)
    coreg.update(StateVector(), now_ts=200.0)  # separation → 1.0 > 0.50
    assert coreg.needs_repair(StateVector()) is True

    controller = _make_controller(genome, coreg=coreg)
    action = controller.choose(
        _in_band_state(), GainVector(exploration_gain=0.0), Mode.EXPLORATION
    )
    assert action.action_type == Action.QUERY_USER
    assert action.source == "coregulation"


def test_protection_restricts_candidates(genome):
    """PROTECTION сужает набор до {WAIT, QUERY_USER, SAFE_PROBE}."""
    controller = _make_controller(genome)
    h = _in_band_state(sigma_world=0.90)
    g = GainVector(exploration_gain=0.0)
    action = controller.choose(h, g, Mode.PROTECTION)
    assert action.action_type in {Action.WAIT, Action.QUERY_USER, Action.SAFE_PROBE}


def test_candidates_from_active_actions_only(genome):
    """Даже если передать все Action, REFUSE не становится кандидатом."""
    controller = _make_controller(genome)
    h = _in_band_state(sigma_user=0.90)
    g = GainVector(exploration_gain=0.0)
    action = controller.choose(h, g, Mode.EXPLORATION, candidates=set(Action))
    assert action.action_type in ACTIVE_ACTIONS
    assert action.action_type != Action.REFUSE


# ----------------------------------------------------------------------
# ε-greedy исследование (§4.3)
# ----------------------------------------------------------------------
def test_epsilon_exploration_applied(genome, monkeypatch):
    """При random() < g7 — случайное действие; иначе детерминированный argmin."""
    controller = _make_controller(genome)
    h = _in_band_state(coreg_separation=0.0)
    g = GainVector(exploration_gain=0.1)

    # random() < ε → ветка random.choice (принудительно CALL_MODEL).
    monkeypatch.setattr("homeostatic_core.controller.random.random", lambda: 0.05)
    monkeypatch.setattr(
        "homeostatic_core.controller.random.choice", lambda seq: Action.CALL_MODEL
    )
    explored = controller.choose(h, g, Mode.EXPLORATION)
    assert explored.action_type == Action.CALL_MODEL
    assert explored.was_explore is True  # ветка ε-greedy помечает исследование

    # random() >= ε → жадный argmin G(a) по тем же кандидатам.
    monkeypatch.setattr("homeostatic_core.controller.random.random", lambda: 0.90)
    ordered = sorted(
        ModeSystem(genome).allowed_actions(Mode.EXPLORATION),
        key=lambda action: action.value,
    )
    expected = min(
        ordered, key=lambda action: controller.expected_free_energy(h, action, g)
    )
    greedy = controller.choose(h, g, Mode.EXPLORATION)
    assert greedy.action_type == expected
    assert greedy.was_explore is False  # жадный выбор — не исследование


# ----------------------------------------------------------------------
# Раздельные ошибки PE (§0.8, §8.9) и PE_world-бонус (§8.2 + 0.9b)
# ----------------------------------------------------------------------
def test_pe_user_pe_world_computed(genome):
    """PE по каждому каналу считается из внешних исходов с весом доверия."""
    trust = TrustScorer(genome)
    controller = _make_controller(genome, trust=trust)
    w_user = trust.get("user")
    w_model = trust.get("model")
    pe = controller.compute_prediction_errors(
        _in_band_state(),
        predicted={"user": 0.5, "world": 0.2},
        actual_user=0.8,
        actual_world=0.6,
    )
    assert pe.pe_user == pytest.approx(abs(0.5 - 0.8) * w_user)
    assert pe.pe_world == pytest.approx(abs(0.2 - 0.6) * w_model)


def test_pe_world_uses_actual_world_source(genome):
    """PE_world взвешивается весом ФАКТИЧЕСКОГО источника мира (§8.9).

    При ``world_source="internet"`` PE_world берёт ``trust["internet"]``, при
    "model" — ``trust["model"]``. Раньше был хардкод "model", из-за чего канал
    ``internet`` (и параметр ``initial_internet``) был write-only.
    """
    trust = TrustScorer(genome)
    trust._weights["internet"] = 0.90
    trust._weights["model"] = 0.10
    controller = _make_controller(genome, trust=trust)

    predicted = {"user": 0.0, "world": 0.0}
    pe_internet = controller.compute_prediction_errors(
        _in_band_state(), predicted=predicted,
        actual_user=None, actual_world=1.0, world_source="internet",
    )
    pe_model = controller.compute_prediction_errors(
        _in_band_state(), predicted=predicted,
        actual_user=None, actual_world=1.0, world_source="model",
    )
    assert pe_internet.pe_world == pytest.approx(1.0 * 0.90)
    assert pe_model.pe_world == pytest.approx(1.0 * 0.10)


def test_high_pe_world_prefers_call_model_over_query_user(genome):
    """Высокий PE_world при хорошей модели пользователя → проверка МИРА, не QUERY_USER.

    §8.9: «при PE_user низком и PE_world высоком → call_model/call_internet
    вместо query_user». Оба «мировых» действия получают одинаковый PE-бонус;
    CALL_INTERNET в текущей эвристике чуть дешевле и сильнее снижает
    sigma_world, поэтому он может обойти CALL_MODEL. Проверяем главное: выбран
    именно world-checking актор, а НЕ QUERY_USER.

    baseline: sigma_user=0.9 (вне полосы → QUERY_USER привлекателен по F),
    sigma_world=0.4 (в полосе → у CALL_* нет F-преимущества). Тогда выбор
    решает PE_world-бонус: при 0.8 — call_model/call_internet, при 0.1 — QUERY_USER.
    """
    controller = _make_controller(genome)
    h = _in_band_state(sigma_user=0.90, sigma_world=0.40)
    g = GainVector(exploration_gain=0.0)
    world_checking = {Action.CALL_MODEL, Action.CALL_INTERNET}

    controller.record_prediction_error(PredictionError(pe_user=0.1, pe_world=0.8))
    chosen = controller.choose(h, g, Mode.EXPLORATION).action_type
    assert chosen in world_checking
    assert chosen != Action.QUERY_USER

    controller.record_prediction_error(PredictionError(pe_user=0.1, pe_world=0.1))
    assert controller.choose(h, g, Mode.EXPLORATION).action_type == Action.QUERY_USER


# ----------------------------------------------------------------------
# Порядок стоимости C(a) (§8.2) — прямая проверка через expected_free_energy
# ----------------------------------------------------------------------
def test_cost_orders_actions(genome):
    """При F=0, g7=0, PE=0, sep=0: G(a)=λ_c·C(a) задаёт полный порядок из 6 точек."""
    controller = _make_controller(genome)
    h = _in_band_state(coreg_separation=0.0)  # F=0, affiliation-член выключен
    g = GainVector(exploration_gain=0.0)      # ΔΣ-член выключен
    values = {
        action: controller.expected_free_energy(h, action, g)
        for action in ACTIVE_ACTIONS
    }
    assert values[Action.WAIT] < values[Action.SELF_PROBE]
    assert values[Action.SELF_PROBE] == pytest.approx(values[Action.SAFE_PROBE])
    assert values[Action.SELF_PROBE] < values[Action.QUERY_USER]
    assert values[Action.QUERY_USER] == pytest.approx(values[Action.CALL_INTERNET])
    assert values[Action.QUERY_USER] < values[Action.CALL_MODEL]


# ----------------------------------------------------------------------
# Общий объект эвристики со щитом (принцип #29)
# ----------------------------------------------------------------------
def test_heuristic_shared_between_shield_and_controller(genome):
    """Контроллер и щит держат ОДИН и тот же HeuristicTransition."""
    heuristic = HeuristicTransition()
    controller = _make_controller(genome, heuristic=heuristic)
    shield = ViabilityShield(genome, heuristic=heuristic)
    assert controller.heuristic is heuristic
    assert shield.heuristic is heuristic
    assert controller.heuristic is shield.heuristic


# ----------------------------------------------------------------------
# Контракт одного тика tick()
# ----------------------------------------------------------------------
def test_tick_returns_contract(genome):  # smoke
    """tick() возвращает (CoreAction, GainVector, Mode, float)."""
    controller = _make_controller(genome)
    action, g_next, mode, free_energy = controller.tick(_in_band_state())
    assert isinstance(action, CoreAction)
    assert isinstance(g_next, GainVector)
    assert isinstance(mode, Mode)
    assert isinstance(free_energy, float)


def test_tick_updates_gains(genome):
    """Высокий интеро-температурный сигнал поднимает threat_gain за один тик."""
    controller = _make_controller(genome)
    g_before = controller.gains.get_all()
    _, g_next, _, _ = controller.tick(_in_band_state(intero_cpu_temp=0.95))
    assert g_next.threat_gain > g_before.threat_gain


def test_positive_reinforcement_raises_action_precision(genome):
    """Падение F (успех) поднимает g2 через avg_delta_plus; заглушка 0.0 — нет.

    Тик 1: дефолтное h (F≈0.23, вне полос). Тик 2: h в полосе (F=0) → между
    тиками δ⁺ = F1 − F2 > 0. Среднее по окну уходит в ĝ², и action_precision
    растёт. До фикса (avg_delta_plus захардкожен 0.0) g2 оставался бы на 1.0.
    """
    controller = _make_controller(genome)
    # Тик 1: F вычисляется из дефолтного состояния (≈0.23); _last_F = F1.
    _, g1, _, f1 = controller.tick(StateVector())
    # Тик 2: всё в полосе → F=0; δ⁺ = max(0, f1 − 0) = f1 > 0.
    _, g2, _, f2 = controller.tick(_in_band_state())
    assert f2 < f1
    # Успех (снижение F) даёт положительное подкрепление → g2 растёт, не падает.
    assert g2.action_precision > g1.action_precision


