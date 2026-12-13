"""
src/homeostatic_core/artifact_store.py

Versioning and rollback of derived artifacts (stage 0.10c).

ArtifactStore manages versions of DERIVED artifacts — predictor weights,
self-model weights, the semantic index, calibration state and trust weights — in
the table homeostatic_core.hc_artifact_versions (migration V011). History tables
(§0.5: state_versions, training_log, genome_log, reproduction_log) are
append-only and irreversible; derived artifacts are versioned and CAN be rolled
back. A silent drift of an artifact is rolled back WITHOUT touching the history:
rollback appends a NEW version carrying the target data and never deletes older
rows (they are only marked is_active = FALSE).

The monotonic ``version`` is a per-(artifact_type, artifact_id) counter starting
at 1; the table's ``id`` is a separate BIGSERIAL. save_version returns the new
``version`` number, and load_at_version / rollback take that same number.
"""

__version__ = "1.0.0"
__description__ = "Versioned derived artifacts with append-only rollback"

import logging
from typing import Any

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from db_manager.db_manager import CoreDBManager
from homeostatic_core.errors import StorageError


# Логгер для модуля
logger = logging.getLogger(__name__)

# Полное имя таблицы: схема указывается всегда (не зависит от search_path).
_TABLE = "homeostatic_core.hc_artifact_versions"


class ArtifactStore:
    """Версионирование и откат производных артефактов (§0.5, V011).

    ``db`` — объект CoreDBManager с context-manager ``connect()``. Каждый
    публичный метод открывает соединение на время операции и завершает
    транзакцию на выходе (psycopg3 commit/rollback через контекст).

    Отличие от StateStore: здесь РАЗРЕШЁН откат в любом режиме — артефакты
    производные и версионируемые, а не необратимая история (§0.5). Откат
    append-only: новая версия с данными цели, старые строки не удаляются.
    """

    def __init__(self, db: CoreDBManager) -> None:
        self._db = db

    # ------------------------------------------------------------------
    # Запись
    # ------------------------------------------------------------------
    def save_version(
        self,
        artifact_type: str,
        artifact_id: str,
        data: bytes,
        metadata: dict[str, Any] | None = None,
    ) -> int:
        """Сохраняет новую версию артефакта и возвращает её номер (version).

        Номер версии = MAX(version) для пары (artifact_type, artifact_id) + 1
        (для первой версии — 1). Прежние активные версии помечаются
        ``is_active = FALSE``; новая строка становится активной. Старые строки
        НЕ удаляются — история версий необратима на уровне данных.

        Допущение: один писатель на артефакт. При конкурентных вызовах
        уникальный индекс (artifact_type, artifact_id, version) отклонит
        проигравшего гонку.
        """
        meta = dict(metadata or {})
        with self._db.connect() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    f"SELECT COALESCE(MAX(version), 0) AS max_version "
                    f"FROM {_TABLE} WHERE artifact_type = %s AND artifact_id = %s",
                    (artifact_type, artifact_id),
                )
                row = cur.fetchone()
                if row is None:
                    raise StorageError("artifact version query returned no row")
                next_version = int(row["max_version"]) + 1

                cur.execute(
                    f"UPDATE {_TABLE} SET is_active = FALSE "
                    "WHERE artifact_type = %s AND artifact_id = %s AND is_active = TRUE",
                    (artifact_type, artifact_id),
                )
                cur.execute(
                    f"INSERT INTO {_TABLE} "
                    "(artifact_type, artifact_id, version, data, metadata, "
                    "created_by, is_active) "
                    "VALUES (%s, %s, %s, %s, %s, %s, TRUE)",
                    (artifact_type, artifact_id, next_version, data, Jsonb(meta), "system"),
                )

        logger.debug(
            "Artifact %s/%s saved as version %s",
            artifact_type,
            artifact_id,
            next_version,
        )
        return next_version

    # ------------------------------------------------------------------
    # Чтение
    # ------------------------------------------------------------------
    def load_latest(self, artifact_type: str, artifact_id: str) -> bytes:
        """Возвращает данные последней (максимальной) версии артефакта.

        Нет ни одной версии — ``StorageError`` (метод обязан вернуть bytes,
        молчаливый None здесь запрещён).
        """
        with self._db.connect() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    f"SELECT data FROM {_TABLE} "
                    "WHERE artifact_type = %s AND artifact_id = %s "
                    "ORDER BY version DESC LIMIT 1",
                    (artifact_type, artifact_id),
                )
                row = cur.fetchone()

        if row is None:
            raise StorageError(
                f"no artifact version found: {artifact_type}/{artifact_id}"
            )
        return bytes(row["data"])

    def load_at_version(
        self, artifact_type: str, artifact_id: str, version_id: int
    ) -> bytes:
        """Возвращает данные конкретной версии ``version_id`` (номер version).

        ``version_id`` — это монотонный номер версии (не BIGSERIAL ``id``),
        тот же, что вернул ``save_version``. Нет такой версии — ``StorageError``.
        """
        with self._db.connect() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    f"SELECT data FROM {_TABLE} "
                    "WHERE artifact_type = %s AND artifact_id = %s AND version = %s",
                    (artifact_type, artifact_id, version_id),
                )
                row = cur.fetchone()

        if row is None:
            raise StorageError(
                f"artifact version not found: "
                f"{artifact_type}/{artifact_id} v{version_id}"
            )
        return bytes(row["data"])

    def list_versions(
        self, artifact_type: str, artifact_id: str
    ) -> list[dict[str, Any]]:
        """Возвращает список версий артефакта с метаданными (по возрастанию version)."""
        with self._db.connect() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    "SELECT id, artifact_type, artifact_id, version, metadata, "
                    "created_by, is_active, ts "
                    f"FROM {_TABLE} "
                    "WHERE artifact_type = %s AND artifact_id = %s "
                    "ORDER BY version ASC",
                    (artifact_type, artifact_id),
                )
                rows = cur.fetchall()

        return [
            {
                "id": int(row["id"]),
                "artifact_type": str(row["artifact_type"]),
                "artifact_id": str(row["artifact_id"]),
                "version": int(row["version"]),
                "metadata": row["metadata"],
                "created_by": str(row["created_by"]),
                "is_active": bool(row["is_active"]),
                "ts": row["ts"],
            }
            for row in rows
        ]

    # ------------------------------------------------------------------
    # Откат (новая версия, НЕ удаление)
    # ------------------------------------------------------------------
    def rollback(
        self, artifact_type: str, artifact_id: str, version_id: int
    ) -> None:
        """Откатывает артефакт к версии ``version_id`` новой записью.

        Реализация append-only (§0.5): читает целевую версию, затем дописывает
        НОВУЮ строку:
        - ``data`` = данные целевой версии;
        - ``version`` = MAX(version) + 1 (монотонность сохраняется);
        - ``is_active = TRUE`` (прежние активные версии → FALSE);
        - ``metadata`` = исходные метаданные цели + ``rolled_back_to`` и
          ``previous_version`` (аудит отката).

        Старые версии НЕ удаляются и не изменяются (кроме флага активности).
        Целевая версия отсутствует — ``StorageError`` (мутирующее намерение
        не может молча «ничего не сделать»).
        """
        with self._db.connect() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    f"SELECT data, metadata FROM {_TABLE} "
                    "WHERE artifact_type = %s AND artifact_id = %s AND version = %s",
                    (artifact_type, artifact_id, version_id),
                )
                target = cur.fetchone()
                if target is None:
                    raise StorageError(
                        f"artifact version not found: "
                        f"{artifact_type}/{artifact_id} v{version_id}"
                    )

                cur.execute(
                    f"SELECT COALESCE(MAX(version), 0) AS max_version "
                    f"FROM {_TABLE} WHERE artifact_type = %s AND artifact_id = %s",
                    (artifact_type, artifact_id),
                )
                max_row = cur.fetchone()
                if max_row is None:
                    raise StorageError("artifact version query returned no row")
                max_version = int(max_row["max_version"])
                new_version = max_version + 1

                meta = dict(target["metadata"] or {})
                meta["rolled_back_to"] = int(version_id)
                meta["previous_version"] = max_version

                cur.execute(
                    f"UPDATE {_TABLE} SET is_active = FALSE "
                    "WHERE artifact_type = %s AND artifact_id = %s AND is_active = TRUE",
                    (artifact_type, artifact_id),
                )
                cur.execute(
                    f"INSERT INTO {_TABLE} "
                    "(artifact_type, artifact_id, version, data, metadata, "
                    "created_by, is_active) "
                    "VALUES (%s, %s, %s, %s, %s, %s, TRUE)",
                    (
                        artifact_type,
                        artifact_id,
                        new_version,
                        bytes(target["data"]),
                        Jsonb(meta),
                        "rollback",
                    ),
                )

        logger.info(
            "Artifact %s/%s rolled back to version %s as new version %s",
            artifact_type,
            artifact_id,
            version_id,
            new_version,
        )


__all__ = ["ArtifactStore"]
