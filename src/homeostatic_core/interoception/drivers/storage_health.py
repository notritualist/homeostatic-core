"""
src/homeostatic_core/interoception/drivers/storage_health.py

Storage integrity risk (intero_storage_risk) via a write_probe on history.

Phase 0 implements a write_probe on the append-only state history: the driver
verifies that homeostatic_core.hc_state_versions is readable and non-empty, so
the identity (append-only history) is not silently broken. Without a database it
reports "missing" (the manager maps that to hold_last 0.0, NOT PROTECTION): a
missing sensor is not a threat. A failed probe reports "error" with risk 1.0
(PROTECTION). wal_lag and checksum_sample are deferred to phase 1+ (they need
replication / pageinspect). A true INSERT probe is intentionally avoided: it
would pollute the identity history, which is append-only.

The sensor reading is the RISK in [0, 1]: 0.0 = healthy, 1.0 = compromised.
"""

import logging
from typing import Any, Optional

from .base import BaseDriver, SensorReading

__version__ = "2.0.0"
__description__ = "Storage health risk driver (write_probe on append-only history)"

# Логгер для модуля
logger = logging.getLogger(__name__)


class StorageHealthDriver(BaseDriver):
    """Риск целостности хранилища по write_probe append-only истории (§9.4).

    ``db`` — CoreDBManager (или None). Без БД драйвер возвращает status
    "missing" (менеджер → hold_last 0.0, НЕ PROTECTION): «датчика нет» — не
    угроза (§hardware_requirements §5.6). С БД выполняется read-probe
    hc_state_versions: история читаема и непуста → риск 0.0; исключение →
    "error" с риском 1.0 (PROTECTION). Настоящий INSERT-пробник запрещён —
    он засорил бы идентичность-историю (append-only).
    """

    name = "storage_health"

    # Пустая история — нормальный старт (до первого тика), лёгкий риск.
    _EMPTY_HISTORY_RISK = 0.1

    def __init__(self, db: Optional[Any] = None) -> None:
        self._db = db

    def read(self, sensor: dict[str, Any]) -> SensorReading:
        if self._db is None:
            # Нет БД — датчик отсутствует (hold_last 0.0, не PROTECTION).
            return SensorReading(0.0, "missing", "no database configured")
        try:
            with self._db.connect() as conn:
                row = conn.execute(
                    "SELECT COUNT(*), MAX(ts) "
                    "FROM homeostatic_core.hc_state_versions"
                ).fetchone()
            count = int(row[0]) if row is not None else 0
            last_ts = row[1] if row is not None else None
            if count > 0 and last_ts is not None:
                return SensorReading(0.0, "ok", f"write_probe ok (rows={count})")
            if count == 0:
                return SensorReading(
                    self._EMPTY_HISTORY_RISK, "ok", "write_probe: empty history"
                )
            # Строки есть, но ts не прочитан — подозрительно.
            return SensorReading(0.8, "ok", "write_probe: rows without ts")
        except Exception as exc:  # noqa: BLE001 — драйвер не бросает наружу
            logger.warning("storage write_probe failed: %s", exc)
            return SensorReading(1.0, "error", f"storage check failed: {exc}")
