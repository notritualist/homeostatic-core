"""
src/homeostatic_core/daemon.py

Thin daemon wrapper around the layer coordinator (stage 0.10c).

Daemon(core, coordinator) does NOT own threads and does NOT duplicate the
LayerCoordinator. start() delegates to coordinator.start(), which spawns the
fast/medium/slow daemon threads; stop() delegates to coordinator.stop(), which
signals one shared Event and joins the threads with a timeout. The core
reference is kept for logging and future phases; the daemon never schedules
work of its own.
"""

__version__ = "1.0.0"
__description__ = "Daemon wrapper delegating start/stop to the layer coordinator"

import logging
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # Импорт только для подсказок типов, чтобы не тянуть слои.
    from homeostatic_core.layers.coordinator import LayerCoordinator


# Логгер для модуля
logger = logging.getLogger(__name__)


class Daemon:
    """Обёртка над LayerCoordinator: только start()/stop(), своих потоков нет.

    ``core`` — фасад HomeostaticCore (нужен для логирования и будущих фаз).
    ``coordinator`` — LayerCoordinator, который реально владеет потоками.
    """

    def __init__(self, core: Any, coordinator: "LayerCoordinator") -> None:
        self._core = core
        self._coordinator = coordinator
        self._running = False

    @property
    def is_running(self) -> bool:
        """True, если фоновые потоки координатора запущены через start()."""
        return self._running

    def start(self) -> None:
        """Запускает фоновые потоки координатора (fast/medium/slow)."""
        if self._running:
            raise RuntimeError("daemon is already running")
        self._coordinator.start()
        self._running = True
        logger.info("Daemon started")

    def stop(self) -> None:
        """Останавливает фоновые потоки координатора (эффект идемпотентен)."""
        self._coordinator.stop()
        if self._running:
            self._running = False
            logger.info("Daemon stopped")


__all__ = ["Daemon"]
