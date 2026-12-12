"""
src/homeostatic_core/interoception/drivers/__init__.py

Sensor driver registry for the interoception layer.

Maps the ``driver:`` field of each sensor in interoception_config.yaml to a
driver instance. ``build_default_drivers`` returns FRESH instances: the
disk_await driver is stateful (it keeps previous I/O counters), so a registry
must not be shared between managers by accident.
"""

from .base import BaseDriver, SensorReading
from .disk_await import DiskAwaitDriver
from .http_probe import HttpProbeDriver
from .instrumented import InstrumentedDriver
from .nvidia_smi import NvidiaSmiDriver
from .process_uptime import ProcessUptimeDriver
from .psutil_driver import PsutilDriver
from .storage_health import StorageHealthDriver
from .thermal_zone import ThermalZoneDriver

__version__ = "1.0.0"
__description__ = "Sensor driver registry"

# Имена драйверов, используемые в конфиге (порядок не важен).
DRIVER_NAMES = (
    "thermal_zone",
    "nvidia_smi",
    "psutil",
    "disk_await",
    "http_probe",
    "storage_health",
    "process_uptime",
    "instrumented",
)


def build_default_drivers() -> dict[str, BaseDriver]:
    """Создаёт СВЕЖИЙ набор драйверов (у disk_await есть состояние)."""
    return {
        "thermal_zone": ThermalZoneDriver(),
        "nvidia_smi": NvidiaSmiDriver(),
        "psutil": PsutilDriver(),
        "disk_await": DiskAwaitDriver(),
        "http_probe": HttpProbeDriver(),
        "storage_health": StorageHealthDriver(),
        "process_uptime": ProcessUptimeDriver(),
        "instrumented": InstrumentedDriver(),
    }


# Реестр по умолчанию — для монитора и удобства. Менеджер предпочитает свежий.
DRIVERS: dict[str, BaseDriver] = build_default_drivers()

__all__ = [
    "DRIVER_NAMES",
    "DRIVERS",
    "BaseDriver",
    "SensorReading",
    "build_default_drivers",
]

