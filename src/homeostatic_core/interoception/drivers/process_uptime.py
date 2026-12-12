"""
src/homeostatic_core/interoception/drivers/process_uptime.py

Restart pressure = uptime / restart_interval_s, read from /proc/uptime.

This is a COUNTER (how long since the last restart relative to an interval),
not a physical sensor — that is why it is marked diagnostic, not critical.
"""

import logging
from pathlib import Path
from typing import Any

from .base import BaseDriver, SensorReading

__version__ = "1.0.0"
__description__ = "Process uptime / restart pressure driver"

# Логгер для модуля
logger = logging.getLogger(__name__)


class ProcessUptimeDriver(BaseDriver):
    """Считает давление перезапуска как uptime / restart_interval_s."""

    name = "process_uptime"

    def __init__(self, uptime_path: Path = Path("/proc/uptime")) -> None:
        self._path = Path(uptime_path)

    def read(self, sensor: dict[str, Any]) -> SensorReading:
        try:
            uptime = float(self._path.read_text(encoding="utf-8").split()[0])
        except (OSError, ValueError, IndexError) as exc:
            return SensorReading(None, "error", f"process_uptime: {exc}")
        interval = float(sensor.get("restart_interval_s", 86400))
        return SensorReading(uptime / interval if interval else 0.0, "ok")
