"""
src/homeostatic_core/debug/caregiver_simulator.py

CaregiverSimulator: a debug-only helper that drives CoregulationManager event
callbacks (contact, separation, breach) for tests and demos without real users.

Silence is not a method: model time apart by calling
``manager.update(h, growing_now_ts)`` without any contact. The simulator only
sends the discrete events the manager understands, so it never bypasses the
manager's state (unlike touching internal fields directly).
"""

import logging

from ..coregulation import CoregulationManager

__version__ = "1.0.0"
__description__ = "Debug caregiver simulator for co-regulation events"

# Логгер для модуля
logger = logging.getLogger(__name__)


class CaregiverSimulator:
    """Симулятор caregiver: шлёт contact/separation/breach нужное число раз."""

    def __init__(
        self,
        manager: CoregulationManager,
        channel_id: str = "caregiver-0",
    ) -> None:
        self._manager = manager
        self._channel_id = channel_id

    @property
    def channel_id(self) -> str:
        """Идентификатор канала, который дёргает симулятор."""
        return self._channel_id

    def contact(self, count: int = 1) -> None:
        """N раз вызывает on_contact (сброс separation, proximity=boost)."""
        for _ in range(count):
            self._manager.on_contact(self._channel_id)

    def separation(self, count: int = 1) -> None:
        """N раз вызывает on_separation (канал становится неактивным)."""
        for _ in range(count):
            self._manager.on_separation(self._channel_id)

    def breach(self, count: int = 1) -> None:
        """N раз вызывает on_breach (trust падает, breach_count растёт)."""
        for _ in range(count):
            self._manager.on_breach(self._channel_id)


__all__ = ["CaregiverSimulator"]
