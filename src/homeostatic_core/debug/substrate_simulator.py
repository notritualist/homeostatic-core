"""
src/homeostatic_core/debug/substrate_simulator.py

SubstrateSimulator: a debug-only fake sensor source for Phase 0.6b tests.

It produces RAW sensor values (in each sensor's own units) for a named scenario
and exposes a set of driver-name -> fake-driver instances so an
InteroceptionManager can be driven without real hardware. The manager then
normalizes these raw values exactly as it would real ones.

Scenarios: normal, gpu_overheat, ram_pressure, disk_full, model_slow,
sensor_failure, high_load_below_knee.
"""

import logging
from typing import Any, Optional

from ..interoception.drivers import DRIVER_NAMES
from ..interoception.drivers.base import BaseDriver, SensorReading

__version__ = "1.0.0"
__description__ = "Debug substrate simulator with named scenarios"

# Логгер для модуля
logger = logging.getLogger(__name__)

# «Нормальные» сырые значения по ключам intero_* (в собственных единицах датчика).
_NORMAL: dict[str, float] = {
    "intero_cpu_temp": 45.0,
    "intero_gpu_temp": 60.0,
    "intero_cpu_load": 20.0,
    "intero_gpu_load": 30.0,
    "intero_gpu_mem": 0.4,
    "intero_ram_pressure": 40.0,
    "intero_disk_space": 50.0,
    "intero_disk_io": 5.0,
    "intero_power_draw": 0.5,
    "intero_net_latency": 0.01,
    "intero_model_latency": 0.5,
    "intero_storage_risk": 0.0,
    "intero_restart_pressure": 0.1,
}

# Допустимые сценарии симулятора.
SCENARIOS = (
    "normal",
    "gpu_overheat",
    "ram_pressure",
    "disk_full",
    "model_slow",
    "sensor_failure",
    "high_load_below_knee",
)


class _SimDriver(BaseDriver):
    """Драйвер-обёртка: отдаёт значение симулятора по ключу сенсора.

    ``None`` моделирует отказ датчика (status="missing"): это ровно та ситуация
    «датчик физически отсутствует» → менеджер сделает hold_last (не danger).
    """

    name = "sim"

    def __init__(self, simulator: "SubstrateSimulator") -> None:
        self._sim = simulator

    def read(self, sensor: dict[str, Any]) -> SensorReading:
        value = self._sim.value_for(sensor.get("key"))
        if value is None:
            return SensorReading(None, "missing", "simulator sensor_failure")
        return SensorReading(value, "ok", "simulator")


class SubstrateSimulator:
    """Отдаёт сырые значения по сценарию и связанный набор фейковых драйверов."""

    def __init__(self, scenario: str = "normal") -> None:
        if scenario not in SCENARIOS:
            raise ValueError(f"unknown scenario {scenario!r}; expected one of {SCENARIOS}")
        self._scenario = scenario

    @property
    def scenario(self) -> str:
        """Имя текущего сценария."""
        return self._scenario

    def value_for(self, key: Optional[str]) -> Optional[float]:
        """Сырое значение для ключа intero_* по текущему сценарию (None = отказ)."""
        if self._scenario == "sensor_failure":
            return None
        if key is None:
            return None
        values = dict(_NORMAL)
        if self._scenario == "gpu_overheat":
            values["intero_gpu_temp"] = 93.0
        elif self._scenario == "ram_pressure":
            values["intero_ram_pressure"] = 96.0
        elif self._scenario == "disk_full":
            values["intero_disk_space"] = 96.0
        elif self._scenario == "model_slow":
            values["intero_model_latency"] = 11.0
        elif self._scenario == "high_load_below_knee":
            # Нормы ~0.68–0.71, то есть ниже knee 0.8 → margin должен остаться 1.0.
            values["intero_cpu_load"] = 87.0
            values["intero_gpu_load"] = 90.0
        return values.get(key)

    def drivers(self) -> dict[str, BaseDriver]:
        """Возвращает {driver_name: драйвер} — все имена ведут к симулятору."""
        sim_driver = _SimDriver(self)
        return {name: sim_driver for name in DRIVER_NAMES}
