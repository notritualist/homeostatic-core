"""
tests/unit/test_types.py

Unit tests for the Phase 0.2 data types. They pin the field sets,
the spec defaults, string enums, serialisation round-trips, clamping
and the separate prediction-error channels.
"""

import dataclasses

import pytest

from homeostatic_core.types import (
    ACTIVE_ACTIONS,
    RESERVED_ACTIONS,
    Action,
    CoreAction,
    GainVector,
    Mode,
    PredictionError,
    SleepReport,
    StateVector,
    Triplet,
    Valence,
    ValenceLabel,
)

# Ожидаемые значения по умолчанию из §3: группы A–E.
EXPECTED_DEFAULTS = {
    "intero_cpu_temp": 0.0,
    "intero_gpu_temp": 0.0,
    "intero_cpu_load": 0.0,
    "intero_gpu_load": 0.0,
    "intero_gpu_mem": 0.0,
    "intero_ram_pressure": 0.0,
    "intero_disk_space": 0.0,
    "intero_disk_io": 0.0,
    "intero_power_draw": 0.0,
    "intero_net_latency": 0.0,
    "intero_model_latency": 0.0,
    "intero_storage_risk": 0.0,
    "intero_restart_pressure": 0.0,
    "budget_margin": 1.0,
    "sleep_pressure": 0.0,
    "viability_margin": 1.0,
    "sigma_self": 0.8,
    "sigma_user": 0.9,
    "sigma_world": 0.7,
    "kappa_calibration": 0.0,
    "chi_contradictions": 0.0,
    "sigma_meta": 1.0,
    "coreg_proximity": 1.0,
    "coreg_trust": 0.8,
    "coreg_separation": 0.0,
    "coreg_internalization": 0.0,
    "proprio_ownership_error": 0.0,
    "proprio_agency_confidence": 0.5,
}


def test_action_str_all_seven_including_refuse() -> None:
    """Action — строковый enum из семи значений, включая REFUSE."""
    assert issubclass(Action, str)
    assert len(Action) == 7
    assert Action.REFUSE.value == "refuse"
    for member in Action:
        assert isinstance(member, str)
        assert member == member.value


def test_mode_str() -> None:
    """Mode — строковый enum с тремя режимами из §6."""
    assert issubclass(Mode, str)
    assert {member.value for member in Mode} == {
        "protection",
        "exploration",
        "stability",
    }


def test_valence_label_str() -> None:
    """ValenceLabel — строковый enum с тремя метками из §5."""
    assert issubclass(ValenceLabel, str)
    assert {member.value for member in ValenceLabel} == {
        "positive",
        "neutral",
        "negative",
    }


def test_gain_vector_has_exactly_seven_fields() -> None:
    """В GainVector ровно семь полей, имена операционные (§4)."""
    names = GainVector.field_names()
    assert len(names) == 7
    assert names == [
        "sensory_precision",
        "action_precision",
        "arousal_gain",
        "inhibition_gain",
        "threat_gain",
        "affiliation_gain",
        "exploration_gain",
    ]


def test_refuse_not_in_active_actions() -> None:
    """REFUSE зарезервирован и не входит в активные действия."""
    assert Action.REFUSE not in ACTIVE_ACTIONS
    assert Action.REFUSE in RESERVED_ACTIONS


def test_active_actions_covers_all_except_refuse() -> None:
    """ACTIVE_ACTIONS — все действия, кроме REFUSE; множества не пересекаются."""
    assert ACTIVE_ACTIONS == frozenset(Action) - {Action.REFUSE}
    assert ACTIVE_ACTIONS.isdisjoint(RESERVED_ACTIONS)


def test_state_defaults() -> None:
    """Дефолты StateVector совпадают со спекой §3."""
    state = StateVector()
    assert len(StateVector.field_names()) == 28
    for name, expected in EXPECTED_DEFAULTS.items():
        assert getattr(state, name) == expected, name


def test_state_json_roundtrip() -> None:
    """StateVector переживает сериализацию в JSON и обратно."""
    state = StateVector(intero_cpu_load=0.6, sigma_self=0.35)
    restored = StateVector.from_json(state.to_json())
    assert restored == state


def test_state_dict_roundtrip() -> None:
    """StateVector переживает сериализацию в словарь; лишние ключи игнорируются."""
    restored = StateVector.from_dict(
        {"intero_gpu_temp": 0.4, "sigma_world": 0.2, "unknown_column": 1.0}
    )
    assert restored.intero_gpu_temp == 0.4
    assert restored.sigma_world == 0.2
    assert not hasattr(restored, "unknown_column")
    assert StateVector.from_dict(restored.to_dict()) == restored


def test_state_list_roundtrip() -> None:
    """StateVector переживает сериализацию в список в порядке полей."""
    state = StateVector(intero_cpu_temp=0.1, proprio_agency_confidence=0.9)
    values = state.to_list()
    assert len(values) == 28
    assert values[0] == 0.1  # первое поле — intero_cpu_temp
    assert StateVector.from_list(values) == state


def test_state_add_sub() -> None:
    """Сложение и вычитание векторов поэлементные и не мутируют исходные."""
    left = StateVector(intero_cpu_load=0.2, sigma_self=0.8)
    right = StateVector(intero_cpu_load=0.3, sigma_self=0.2)

    total = left + right
    assert total.intero_cpu_load == pytest.approx(0.5)
    assert total.sigma_self == pytest.approx(1.0)

    difference = left - right
    assert difference.intero_cpu_load == pytest.approx(-0.1)
    assert difference.sigma_self == pytest.approx(0.6)

    assert left.sigma_self == 0.8  # исходный вектор не изменился


def test_state_distance() -> None:
    """distance_to возвращает евклидово расстояние между векторами."""
    origin = StateVector()
    assert origin.distance_to(StateVector()) == pytest.approx(0.0)

    shifted = StateVector(intero_cpu_load=0.3, intero_gpu_load=0.4)
    assert origin.distance_to(shifted) == pytest.approx(0.5)


def test_state_clamp() -> None:
    """clamp ограничивает только перечисленные поля и возвращает новый вектор."""
    state = StateVector(sigma_self=0.05, intero_cpu_temp=1.5, budget_margin=2.0)
    clamped = state.clamp({"sigma_self": (0.2, 0.5), "intero_cpu_temp": (0.0, 1.0)})

    assert clamped.sigma_self == 0.2
    assert clamped.intero_cpu_temp == 1.0
    assert clamped.budget_margin == 2.0  # поле вне bounds не меняется
    assert state.sigma_self == 0.05      # исходный вектор не изменился


def test_group_of() -> None:
    """group_of возвращает букву группы A–E и падает на неизвестном поле."""
    assert StateVector.group_of("intero_cpu_temp") == "A"
    assert StateVector.group_of("budget_margin") == "B"
    assert StateVector.group_of("sigma_self") == "C"
    assert StateVector.group_of("coreg_trust") == "D"
    assert StateVector.group_of("proprio_agency_confidence") == "E"

    with pytest.raises(ValueError):
        StateVector.group_of("not_a_state_field")


def test_max_intero() -> None:
    """max_intero учитывает только поля группы A."""
    assert StateVector().max_intero() == 0.0

    state = StateVector(intero_cpu_load=0.4, intero_gpu_temp=0.7, sigma_meta=1.0)
    assert state.max_intero() == pytest.approx(0.7)


def test_gain_clamp() -> None:
    """clamp усилений уважает полосы и не мутирует исходный вектор."""
    gains = GainVector(arousal_gain=2.0, exploration_gain=-1.0)
    clamped = gains.clamp({
        "arousal_gain": (0.0, 1.0),
        "exploration_gain": (0.0, 0.3),
    })

    assert clamped.arousal_gain == 1.0
    assert clamped.exploration_gain == 0.0
    assert clamped.threat_gain == 0.0
    assert gains.arousal_gain == 2.0


def test_core_action_roundtrip() -> None:
    """CoreAction переживает словарь, action_type остаётся Action."""
    action = CoreAction(
        action_type=Action.CALL_MODEL,
        parameters={"prompt": "check"},
        confidence=0.7,
        reasoning="unit test",
    )
    restored = CoreAction.from_dict(action.to_dict())

    assert restored == action
    assert restored.action_type is Action.CALL_MODEL
    assert restored.source == "controller"


def test_core_action_was_explore_roundtrip() -> None:
    """Флаг was_explore сохраняется при сериализации; по умолчанию False."""
    explored = CoreAction(
        action_type=Action.CALL_MODEL,
        parameters={},
        confidence=0.3,
        reasoning="epsilon-greedy exploration",
        was_explore=True,
    )
    restored = CoreAction.from_dict(explored.to_dict())

    assert restored == explored
    assert restored.was_explore is True

    # Жадный выбор по умолчанию не помечается как исследование.
    greedy = CoreAction(
        action_type=Action.WAIT,
        parameters={},
        confidence=0.5,
        reasoning="greedy",
    )
    assert greedy.was_explore is False
    assert CoreAction.from_dict(greedy.to_dict()).was_explore is False


def test_triplet_creation() -> None:
    """Triplet собирается из полей §10.3 без потерь."""
    triplet = Triplet(
        id=1,
        ts="2026-12-12T00:00:00Z",
        tick=5,
        phase="medium",
        h_t=StateVector(),
        g_t=GainVector(),
        action=Action.WAIT,
        h_next=StateVector(intero_cpu_load=0.1),
        predicted_next={"intero_cpu_load": 0.05},
        F_before=0.1,
        F_after=0.05,
        valence=Valence(scalar=0.2, label=ValenceLabel.POSITIVE),
        ownership_error=0.0,
        was_own_action=True,
        was_explore=False,
        pe_user=0.01,
        pe_world=0.02,
        session_id="session-1",
        context={"note": "unit"},
    )

    assert triplet.tick == 5
    assert triplet.action is Action.WAIT
    assert triplet.valence.label is ValenceLabel.POSITIVE
    assert triplet.pe_user == 0.01
    assert triplet.context == {"note": "unit"}


def test_sleep_report_empty() -> None:
    """SleepReport.empty() отдаёт пустой отчёт в режиме STABILITY."""
    report = SleepReport.empty()

    assert isinstance(report, SleepReport)
    assert report.mode is Mode.STABILITY
    assert report.replayed == 0
    assert report.twitches == 0
    assert report.pruned == 0
    assert report.consolidated == 0
    assert report.calibration_error == 0.0
    assert report.sleep_pressure_after == 0.0


def test_prediction_error_roundtrip() -> None:
    """PredictionError переживает сериализацию в словарь и обратно."""
    error = PredictionError(pe_user=0.2, pe_world=0.3)
    restored = PredictionError.from_dict(error.to_dict())

    assert restored == error
    assert PredictionError() == PredictionError(pe_user=0.0, pe_world=0.0)


def test_triplet_contains_pe_fields() -> None:
    """В Triplet есть отдельные поля pe_user и pe_world (§0.8)."""
    names = [f.name for f in dataclasses.fields(Triplet)]
    assert "pe_user" in names
    assert "pe_world" in names

    names = [f.name for f in dataclasses.fields(PredictionError)]
    assert names == ["pe_user", "pe_world"]
