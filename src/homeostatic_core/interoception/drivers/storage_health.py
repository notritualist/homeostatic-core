"""
src/homeostatic_core/interoception/drivers/storage_health.py

Storage integrity risk (intero_storage_risk).

On 0.6b this is a deliberate STUB that always returns 0.0 ("healthy"). Real
checks (wal_lag, checksum_sample, write_probe) require the database and live in
stage 0.10b. Keeping it a stub guarantees that the 0.6b tests stay DB-free.
"""

import logging
from typing import Any

from .base import BaseDriver, SensorReading

__version__ = "1.0.0"
__description__ = "Storage health risk driver (stub on 0.6b)"

# Логгер для модуля
logger = logging.getLogger(__name__)


class StorageHealthDriver(BaseDriver):
    """Возвращает риск целостности хранилища. На 0.6b — заглушка 0.0."""

    name = "storage_health"

    def read(self, sensor: dict[str, Any]) -> SensorReading:
        # Реальные wal_lag/checksum_sample/write_probe — этап 0.10b (нужна БД).
        return SensorReading(0.0, "ok", "stub: always healthy on 0.6b")
