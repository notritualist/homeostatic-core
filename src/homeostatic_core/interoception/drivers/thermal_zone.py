"""
src/homeostatic_core/interoception/drivers/thermal_zone.py

Reads CPU temperature from /sys/class/thermal/thermal_zoneN chosen by zone TYPE.

Thermal zone numbering differs across machines (zone0 may be a chipset "acpitz"
or Wi-Fi "iwlwifi_1"), so the driver matches the /type content against a regex
with ``re.fullmatch`` (e.g. "x86_pkg_temp|k10temp"), never by a fixed index.
"""

import logging
import re
from pathlib import Path
from typing import Any

from .base import BaseDriver, SensorReading

__version__ = "1.0.0"
__description__ = "thermal_zone CPU temperature driver (matched by zone type)"

# Логгер для модуля
logger = logging.getLogger(__name__)


class ThermalZoneDriver(BaseDriver):
    """Читает температуру CPU из thermal-зоны, найденной по ``type_pattern``.

    ``base_dir`` инжектируется, чтобы в тестах подменять /sys на tmp_path.
    Сырое значение домножается на ``scale`` (обычно 0.001: миллиградусы → °C).
    """

    name = "thermal_zone"

    def __init__(self, base_dir: Path = Path("/sys/class/thermal")) -> None:
        self._base = Path(base_dir)

    def read(self, sensor: dict[str, Any]) -> SensorReading:
        pattern = sensor.get("type_pattern")
        scale = float(sensor.get("scale", 1.0))
        if not isinstance(pattern, str) or not pattern:
            return SensorReading(None, "error", "no type_pattern")
        if not self._base.exists():
            return SensorReading(None, "missing", "no /sys/class/thermal")
        for zone in sorted(self._base.glob("thermal_zone*")):
            try:
                zone_type = (zone / "type").read_text(encoding="utf-8").strip()
            except OSError:
                continue
            if re.fullmatch(pattern, zone_type):
                try:
                    raw = float((zone / "temp").read_text(encoding="utf-8").strip())
                except (OSError, ValueError):
                    return SensorReading(None, "error", f"cannot read {zone.name}/temp")
                return SensorReading(raw * scale, "ok", f"{zone.name}:{zone_type}")
        return SensorReading(None, "missing", f"no zone matching {pattern!r}")
