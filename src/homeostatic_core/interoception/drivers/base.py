"""
src/homeostatic_core/interoception/drivers/base.py

Base types and interface for substrate sensor drivers.

A driver turns one sensor configuration (a dict from interoception_config.yaml)
into a SensorReading: a raw value plus a status of ok / missing / error. Timing
and the stale decision are NOT the driver's job: the manager treats a sensor
that stops producing fresh values as stale. The storage-health driver runs a
write_probe on the append-only history from phase 0 (wal_lag / checksum_sample
are deferred to phase 1+); the HTTP probe's live path is deferred to phase 2+
(null-endpoint handling on 0.6b).
"""

from dataclasses import dataclass
from typing import Any, Optional

__version__ = "1.0.0"
__description__ = "Sensor reading value object and driver base class"


@dataclass
class SensorReading:
    """Одно показание датчика: сырое значение плюс статус.

    status:
      ok      — значение валидно. ``value`` может быть ``None``, если драйверу
                нужны два замера (disk_await на первом poll: «здоров, но дельты
                ещё нет»). Менеджер трактует такое как «свежего числа нет».
      missing — датчик физически отсутствует или не сконфигурирован;
      error   — драйвер вернул исключение (логгируется менеджером как WARNING).
    """

    value: Optional[float]
    status: str
    note: str = ""


class BaseDriver:
    """Базовый класс драйвера датчика. Наследники реализуют ``read``.

    Каждый драйвер принимает описание сенсора (dict из YAML) и возвращает
    ``SensorReading``. Драйвер не бросает исключений наружу: любые сбои
    превращаются в ``status="error"`` — контур не должен падать из-за датчика.
    """

    name: str = "base"

    def read(self, sensor: dict[str, Any]) -> SensorReading:  # pragma: no cover - abstract
        """Читает одно показание по описанию сенсора."""
        raise NotImplementedError
