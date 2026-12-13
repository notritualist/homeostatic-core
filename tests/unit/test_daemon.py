"""
tests/unit/test_daemon.py

Unit tests for the Phase 0.10c Daemon wrapper (DB-free, no real threads).

Daemon delegates start/stop to the layer coordinator and never owns threads of
its own. These tests use a duck-typed mock coordinator to verify delegation, the
is_running flag, the "already running" guard and the harmless repeated stop(),
without spawning any real thread.
"""

from typing import Any, cast

import pytest

from homeostatic_core.daemon import Daemon


class _MockCoordinator:
    """Мок LayerCoordinator: считает start()/stop(), потоков не поднимает."""

    def __init__(self) -> None:
        self.started = 0
        self.stopped = 0

    def start(self) -> None:
        self.started += 1

    def stop(self) -> None:
        self.stopped += 1


def _daemon(coord: _MockCoordinator) -> Daemon:
    """Оборачивает mock-координатор в Daemon (duck-typed: нужен только start/stop)."""
    return Daemon(core=None, coordinator=cast(Any, coord))


def test_daemon_starts_and_stops() -> None:
    """start() делегирует координатору и поднимает флаг; stop() опускает его."""
    coord = _MockCoordinator()
    daemon = _daemon(coord)

    assert daemon.is_running is False
    daemon.start()
    assert daemon.is_running is True
    assert coord.started == 1  # start делегирован координатору

    daemon.stop()
    assert daemon.is_running is False
    assert coord.stopped == 1  # stop делегирован координатору


def test_daemon_double_start_raises() -> None:
    """Повторный start() без stop() — RuntimeError, координатор не дёргается дважды."""
    coord = _MockCoordinator()
    daemon = _daemon(coord)
    daemon.start()

    with pytest.raises(RuntimeError, match="daemon is already running"):
        daemon.start()
    assert coord.started == 1


def test_daemon_stop_is_idempotent() -> None:
    """Повторный stop() безвреден: флаг уже False, ошибки нет (делегирование есть)."""
    coord = _MockCoordinator()
    daemon = _daemon(coord)
    daemon.start()

    daemon.stop()
    daemon.stop()  # второй stop безвреден

    assert daemon.is_running is False
    # stop() делегируется координатору при каждом вызове (идемпотентен по флагу).
    assert coord.stopped == 2
