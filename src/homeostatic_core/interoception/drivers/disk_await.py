"""
src/homeostatic_core/interoception/drivers/disk_await.py

Approximate disk I/O await from /sys/block/<dev>/stat.

The counters there are cumulative since boot, so an absolute reading is
meaningless. The driver keeps the previous counters and reports the average
await over the interval between two polls:
    await_ms = (Δread_ticks + Δwrite_ticks) / (Δread_ios + Δwrite_ios)
On the first poll (no previous sample) it returns (None, "ok") — "healthy but
no delta yet"; the manager treats a None value as hold_last.
"""

import logging
from pathlib import Path
from typing import Any, Optional

from .base import BaseDriver, SensorReading

__version__ = "1.0.0"
__description__ = "Disk await driver based on /sys/block stat deltas"

# Логгер для модуля
logger = logging.getLogger(__name__)


class DiskAwaitDriver(BaseDriver):
    """Считает средний await по ДЕЛЬТАМ счётчиков /sys/block/<dev>/stat.

    Хранит предыдущие счётчики между вызовами — поэтому драйвер с состоянием:
    его нельзя случайно переиспользовать между разными менеджерами.
    """

    name = "disk_await"

    def __init__(self, block_dir: Path = Path("/sys/block")) -> None:
        self._block = Path(block_dir)
        # Предыдущий снимок: {"device", "read_ios", "read_ticks", "write_ios", "write_ticks"}
        self._prev: Optional[dict[str, Any]] = None

    def _pick_device(self, device: Any) -> Optional[str]:
        if isinstance(device, str) and device and device != "auto":
            return device
        try:
            for entry in sorted(self._block.iterdir()):
                name = entry.name
                if name.startswith(("loop", "ram", "dm-", "sr")):
                    continue
                return name
        except OSError:
            return None
        return None

    def _read_stat(self, device: str) -> dict[str, float]:
        parts = (self._block / device / "stat").read_text(encoding="utf-8").split()
        return {
            "read_ios": float(parts[0]),
            "read_ticks": float(parts[3]),
            "write_ios": float(parts[4]),
            "write_ticks": float(parts[7]),
        }

    def read(self, sensor: dict[str, Any]) -> SensorReading:
        device = self._pick_device(sensor.get("device", "auto"))
        if device is None:
            return SensorReading(None, "missing", "no block device")
        try:
            current = self._read_stat(device)
        except (OSError, ValueError, IndexError) as exc:
            return SensorReading(None, "error", f"disk_await: {exc}")

        # Первый замер по этому устройству → запоминаем и сообщаем «дельты нет».
        if self._prev is None or self._prev.get("device") != device:
            self._prev = {"device": device, **current}
            return SensorReading(None, "ok", f"{device}: first poll, no delta yet")

        d_read_ios = current["read_ios"] - self._prev["read_ios"]
        d_read_ticks = current["read_ticks"] - self._prev["read_ticks"]
        d_write_ios = current["write_ios"] - self._prev["write_ios"]
        d_write_ticks = current["write_ticks"] - self._prev["write_ticks"]
        self._prev = {"device": device, **current}

        total_ios = d_read_ios + d_write_ios
        if total_ios <= 0:
            return SensorReading(None, "ok", f"{device}: no io delta")
        return SensorReading((d_read_ticks + d_write_ticks) / total_ios, "ok", device)
