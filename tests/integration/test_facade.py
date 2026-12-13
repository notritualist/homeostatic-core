"""
tests/integration/test_facade.py

Integration tests for the Phase 0.10c HomeostaticCore facade (DB-free).

The facade is assembled with the in-memory store (``db_config=None``), so these
tests need no PostgreSQL. Heavy sensors are replaced by tiny duck-typed mocks so
the tests are fast and deterministic. Five tests cover the §10.10c list and the
two documented pitfalls:

1. tick returns a CoreAction;
2. tick calls medium ONLY (the controller is not stepped separately);
3. tick passes the fast-layer h2 (not the stale store h) to medium;
4. fast_tick returns a ShieldResult;
5. observe updates trust and PE without touching intero_*.
"""

from typing import Any, cast

import pytest

from homeostatic_core import HomeostaticCore
from homeostatic_core.types import (
    ACTIVE_ACTIONS,
    Action,
    CoreAction,
    ShieldResult,
    StateVector,
)


# ----------------------------------------------------------------------
# Моки (duck-typed, без датчиков/БД)
# ----------------------------------------------------------------------
class _MockFast:
    """Подменяет FastLayer: возвращает заранее заданные (h2, ShieldResult)."""

    def __init__(self, h2: StateVector | None = None, result: ShieldResult | None = None):
        self._h2 = h2 if h2 is not None else StateVector()
        self._result = result if result is not None else ShieldResult(blocked=False)
        self.calls = 0

    def tick(self, h, tick=0, phase=None):
        self.calls += 1
        return self._h2, self._result


class _MockMedium:
    """Подменяет MediumLayer: фиксирует полученный h и число вызовов tick."""

    def __init__(self, action: CoreAction | None = None):
        self._action = action or CoreAction(
            action_type=Action.WAIT,
            parameters={},
            confidence=0.5,
            reasoning="mock",
            source="controller",
        )
        self.calls = 0
        self.received_h = StateVector()

    def tick(self, h, tick=0, phase=None):
        self.calls += 1
        self.received_h = h
        return self._action


class _SentinelController:
    """Контроллер-часовой: падает, если фасад вызовет его tick() отдельно."""

    def __init__(self):
        self.calls = 0

    def tick(self, h):
        self.calls += 1
        raise AssertionError("controller.tick must not be called by HomeostaticCore.tick")


# ----------------------------------------------------------------------
# 1. tick возвращает действие
# ----------------------------------------------------------------------
def test_facade_tick_returns_action():
    """tick() прогоняет реальный medium-цикл и возвращает CoreAction."""
    core = HomeostaticCore(prod_mode=False)
    cast(Any, core)._fast = _MockFast(h2=StateVector(intero_cpu_temp=0.3, viability_margin=0.9))

    action = core.tick(now_ts=1000.0)

    assert isinstance(action, CoreAction)
    assert action.action_type in ACTIVE_ACTIONS


# ----------------------------------------------------------------------
# 2. tick зовёт ТОЛЬКО medium (контроллер не шагает отдельно)
# ----------------------------------------------------------------------
def test_facade_tick_calls_medium_only():
    """tick() зовёт medium.tick, но НЕ controller.tick (нет двойного шага gains)."""
    core = HomeostaticCore(prod_mode=False)
    medium = _MockMedium()
    sentinel = _SentinelController()
    cast(Any, core)._fast = _MockFast()
    cast(Any, core)._medium = medium
    cast(Any, core)._controller = sentinel

    action = core.tick(now_ts=1000.0)

    assert medium.calls == 1
    assert sentinel.calls == 0
    assert isinstance(action, CoreAction)


# ----------------------------------------------------------------------
# 3. medium получает свежий h2 от fast, а не старое h из store
# ----------------------------------------------------------------------
def test_facade_tick_passes_h2_from_fast():
    """medium.tick получает h2 от fast (intero_cpu_temp=0.42), а не h из store."""
    core = HomeostaticCore(prod_mode=False)
    marker = StateVector(intero_cpu_temp=0.42, sigma_user=0.55)
    medium = _MockMedium()
    cast(Any, core)._fast = _MockFast(h2=marker)
    cast(Any, core)._medium = medium

    core.tick(now_ts=1000.0)

    assert medium.received_h is marker
    assert medium.received_h.intero_cpu_temp == 0.42


# ----------------------------------------------------------------------
# 4. fast_tick возвращает ShieldResult
# ----------------------------------------------------------------------
def test_facade_fast_tick_returns_shield_result():
    """fast_tick() возвращает результат щита с флагом blocked."""
    core = HomeostaticCore(prod_mode=False)
    cast(Any, core)._fast = _MockFast(
        h2=StateVector(),
        result=ShieldResult(blocked=True, violations=["demo"]),
    )

    result = core.fast_tick()

    assert isinstance(result, ShieldResult)
    assert result.blocked is True


# ----------------------------------------------------------------------
# 5. observe обновляет trust и PE, не трогая intero_*
# ----------------------------------------------------------------------
def test_facade_observe_updates_trust_and_pe():
    """observe() обновляет вес доверия и PE, но не меняет intero_* в h."""
    core = HomeostaticCore(prod_mode=False)
    h_before = core.get_state()
    trust_before = core._trust.get("user")

    core.observe(0.2, "user", "factual")   # задаёт baseline prediction
    core.observe(0.9, "user", "factual")   # mismatch → trust падает, PE растёт

    assert core._trust.get("user") < trust_before
    assert core.get_prediction_errors().pe_user > 0.0
    assert core.get_state().intero_cpu_temp == h_before.intero_cpu_temp
    assert core._last_observation is not None
    assert core._last_observation["source"] == "user"


# ----------------------------------------------------------------------
# 6. observe не «протекает» между каналами PE (принцип #22, §0.8)
# ----------------------------------------------------------------------
def test_observe_does_not_leak_pe_channels():
    """Наблюдение за миром НЕ меняет PE_user и наоборот — раздельные каналы."""
    core = HomeostaticCore(prod_mode=False)

    # Создаём ненулевой PE_user двумя наблюдениями пользователя.
    core.observe(0.1, "user", "factual")
    core.observe(0.9, "user", "factual")
    pe_after_user = core.get_prediction_errors()
    assert pe_after_user.pe_user > 0.0
    assert pe_after_user.pe_world == 0.0  # мир ещё не наблюдался

    # Наблюдение за миром (model) не должно трогать pe_user.
    core.observe(0.2, "model", "factual")
    core.observe(0.8, "model", "factual")
    pe_after_world = core.get_prediction_errors()
    assert pe_after_world.pe_user == pytest.approx(pe_after_user.pe_user)  # не протёк
    assert pe_after_world.pe_world > 0.0


# ----------------------------------------------------------------------
# 7. kappa_calibration = max(err_user, err_world) (§15.2, оба порога < 0.10)
# ----------------------------------------------------------------------
def test_kappa_reflects_worst_calibration_channel() -> None:
    """Наблюдательная дуга замкнута по ХУДШЕМУ каналу калибровки.

    Высокий PE_user при НЕнаблюдавшемся мире (err_world = 0) обязан поднять
    kappa: раньше в контур был замкнут только мир, и пользовательский EMA
    оставался сиротой (pe_user_smoothing был инертен).
    """
    core = HomeostaticCore(prod_mode=False)

    # PE_user высокий, мир не наблюдался → err_world = 0.
    core.observe(0.1, "user", "factual")
    core.observe(0.9, "user", "factual")

    assert core.get_prediction_errors().pe_world == 0.0
    errs = core.get_calibration_errors()
    assert errs["pe_user"] > 0.0
    assert errs["pe_world"] == 0.0
    # Наблюдательная дуга применяет max(err_user, err_world) — kappa растёт от
    # пользовательского канала (до фикса оставалась бы 0.0).
    assert core._pending_kappa > 0.0
