"""
tests/unit/test_calibration.py

Unit tests for the Phase 0.9b separate PE calibration, DB-free.

Nine tests cover the two independent EMA channels (PE_user and PE_world never
mix), convergence of each channel, the predictive-goal read-out (which takes h
because the goals live in the state vector), reset, and the principle-#22
guarantee that calibration only accepts an externally supplied error (the
tracker has no method that derives PE from h_t).
"""

import inspect

import pytest

from homeostatic_core.calibration import CalibrationTracker
from homeostatic_core.genome_registry import GenomeRegistry
from homeostatic_core.types import StateVector


@pytest.fixture(scope="module")
def genome():
    registry = GenomeRegistry()
    registry.load_yaml()
    return registry


def test_pe_user_recorded(genome):
    """Первое значение PE_user сдвигает канал user на smoothing·pe."""
    tracker = CalibrationTracker(genome)
    smoothing = float(genome.get_pe_params()["pe_user_smoothing"])
    tracker.record_pe_user(1.0)
    assert tracker.get_calibration_error_user() == pytest.approx(smoothing)


def test_pe_world_recorded(genome):
    """Первое значение PE_world сдвигает канал world на smoothing·pe."""
    tracker = CalibrationTracker(genome)
    smoothing = float(genome.get_pe_params()["pe_world_smoothing"])
    tracker.record_pe_world(1.0)
    assert tracker.get_calibration_error_world() == pytest.approx(smoothing)


def test_pe_channels_independent(genome):
    """Обновление канала user НЕ влияет на канал world и наоборот (§0.8)."""
    tracker = CalibrationTracker(genome)
    for _ in range(50):
        tracker.record_pe_user(1.0)
    assert tracker.get_calibration_error_user() > 0.5
    assert tracker.get_calibration_error_world() == pytest.approx(0.0)

    for _ in range(50):
        tracker.record_pe_world(0.8)
    # world догнал своё значение, а user остался на прежнем уровне.
    assert tracker.get_calibration_error_world() > 0.5
    assert tracker.get_calibration_error_user() == pytest.approx(1.0, abs=1e-3)


def test_calibration_error_user_converges(genome):
    """Канал user сходится к постоянному входу 0.5."""
    tracker = CalibrationTracker(genome)
    for _ in range(100):
        tracker.record_pe_user(0.5)
    assert tracker.get_calibration_error_user() == pytest.approx(0.5, abs=1e-6)


def test_calibration_error_world_converges(genome):
    """Канал world сходится к постоянному входу 0.25."""
    tracker = CalibrationTracker(genome)
    for _ in range(100):
        tracker.record_pe_world(0.25)
    assert tracker.get_calibration_error_world() == pytest.approx(0.25, abs=1e-6)


def test_predictive_goal_errors_computed(genome):
    """get_predictive_goal_errors(h) — read-out четырёх целевых переменных (§8.10)."""
    tracker = CalibrationTracker(genome)
    h = StateVector(
        sigma_world=0.42,
        sigma_self=0.33,
        chi_contradictions=0.07,
        kappa_calibration=0.03,
    )
    goals = tracker.get_predictive_goal_errors(h)
    assert goals == pytest.approx(
        {
            "world_model_accuracy": 0.42,
            "self_model_accuracy": 0.33,
            "belief_coherence": 0.07,
            "calibration_accuracy": 0.03,
        }
    )


def test_calibration_requires_external_referent(genome):
    """record_pe_user принимает ТОЛЬКО pe — никаких h/predicted (принцип #22)."""
    tracker = CalibrationTracker(genome)
    signature = inspect.signature(tracker.record_pe_user)
    params = [name for name in signature.parameters if name != "self"]
    assert params == ["pe"]


def test_no_self_scoring_inside_contour(genome):
    """Трекер не вычисляет PE из h: калибровка меняется только через record_pe_*."""
    tracker = CalibrationTracker(genome)
    h = StateVector(sigma_user=0.9, sigma_world=0.9)
    # Многократное чтение h не создаёт ошибку калибровки.
    for _ in range(10):
        tracker.get_predictive_goal_errors(h)
    assert tracker.get_calibration_error_user() == pytest.approx(0.0)
    assert tracker.get_calibration_error_world() == pytest.approx(0.0)
    # Нет метода, который посчитал бы PE из состояния.
    for forbidden in ("compute_pe", "score_from_state", "evaluate_pe", "self_score"):
        assert not hasattr(tracker, forbidden)


def test_reset_clears_state(genome):
    """reset() обнуляет оба канала калибровки."""
    tracker = CalibrationTracker(genome)
    for _ in range(20):
        tracker.record_pe_user(0.8)
        tracker.record_pe_world(0.6)
    tracker.reset()
    assert tracker.get_calibration_error_user() == pytest.approx(0.0)
    assert tracker.get_calibration_error_world() == pytest.approx(0.0)
