"""
src/homeostatic_core/interoception/drivers/psutil_driver.py

Reads base substrate metrics through psutil — the most portable source that
works on bare metal, VMs and containers alike: cpu_percent, virtual_memory
and disk_usage. The psutil module is injectable so tests need no real system.
"""

import logging
from typing import Any, Optional

import psutil

from .base import BaseDriver, SensorReading

__version__ = "1.0.0"
__description__ = "psutil-based base substrate metrics driver"

# Логгер для модуля
logger = logging.getLogger(__name__)


class PsutilDriver(BaseDriver):
    """Читает метрики через psutil: cpu_percent / virtual_memory / disk_usage."""

    name = "psutil"

    def __init__(self, psutil_module: Any = None) -> None:
        # Инъекция модуля psutil нужна только для тестов (без реальной системы).
        self._ps = psutil_module if psutil_module is not None else psutil

    def read(self, sensor: dict[str, Any]) -> SensorReading:
        method = sensor.get("method")
        try:
            if method == "cpu_percent":
                # Короткий интервал даёт не мгновенный ноль, а реальное среднее.
                return SensorReading(float(self._ps.cpu_percent(interval=0.1)), "ok")
            if method == "virtual_memory":
                field = sensor.get("field", "percent")
                return SensorReading(float(getattr(self._ps.virtual_memory(), field)), "ok")
            if method == "disk_usage":
                field = sensor.get("field", "percent")
                usage = self._ps.disk_usage(sensor.get("path", "/"))
                return SensorReading(float(getattr(usage, field)), "ok")
        except Exception as exc:  # noqa: BLE001 - драйвер не должен падать
            return SensorReading(None, "error", f"psutil: {exc}")
        return SensorReading(None, "error", f"unknown psutil method {method!r}")
