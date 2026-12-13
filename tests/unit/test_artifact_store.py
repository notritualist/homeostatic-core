"""
tests/unit/test_artifact_store.py

Unit tests for the Phase 0.10c ArtifactStore (V011).

The tests use a live PostgreSQL through CoreDBManager and fail (do not skip)
when the database is unavailable, exactly like test_state_store.py. Before and
after every test the artifact table is truncated with RESTART IDENTITY, so
ids/versions are deterministic. Do not run this file concurrently with another
pytest process against the same database: both truncate the shared table.

Seven tests match the spec §10.10c list:
save+load_latest, load_at_version, rollback as a NEW version, list_versions,
history is not affected by an artifact rollback, multiple artifact types, and
monotonic versions.
"""

from collections.abc import Iterator

import pytest

from db_manager.db_manager import CoreDBManager
from homeostatic_core.artifact_store import ArtifactStore
from homeostatic_core.errors import StorageError


_TABLE = "homeostatic_core.hc_artifact_versions"


@pytest.fixture(scope="module")
def db() -> CoreDBManager:
    """Создаёт CoreDBManager и гарантирует, что миграции применены."""
    manager = CoreDBManager()
    assert manager.ensure_schema_ready(), (
        "PostgreSQL schema is not ready: check that the database is running "
        "and configs/postgres_config.yaml / .env are correct"
    )
    return manager


@pytest.fixture()
def clean_artifacts(db: CoreDBManager) -> Iterator[None]:
    """Очищает таблицу версий артефактов до и после каждого теста.

    На hc_artifact_versions нет внешних ссылок, поэтому TRUNCATE без CASCADE
    разрешён. RESTART IDENTITY сбрасывает BIGSERIAL ``id``.
    """

    def truncate() -> None:
        with db.connect() as conn:
            conn.execute(f"TRUNCATE {_TABLE} RESTART IDENTITY")

    truncate()
    yield
    truncate()


@pytest.fixture()
def store(db: CoreDBManager, clean_artifacts: None) -> ArtifactStore:
    """ArtifactStore на чистой таблице."""
    return ArtifactStore(db)


def test_save_and_load_latest(store: ArtifactStore) -> None:
    """Версии растут, load_latest отдаёт данные последней."""
    first = store.save_version("predictor", "p1", b"weights-v1", {"tick": 1})
    assert first == 1
    assert store.load_latest("predictor", "p1") == b"weights-v1"

    second = store.save_version("predictor", "p1", b"weights-v2", {"tick": 2})
    assert second == 2
    assert store.load_latest("predictor", "p1") == b"weights-v2"


def test_load_at_version(store: ArtifactStore) -> None:
    """load_at_version читает конкретную версию; несуществующую — StorageError."""
    store.save_version("predictor", "p1", b"v1", {})
    store.save_version("predictor", "p1", b"v2", {})

    assert store.load_at_version("predictor", "p1", 1) == b"v1"
    assert store.load_at_version("predictor", "p1", 2) == b"v2"

    with pytest.raises(StorageError, match="artifact version not found"):
        store.load_at_version("predictor", "p1", 99)


def test_rollback_creates_new_version(store: ArtifactStore) -> None:
    """Откат дописывает НОВУЮ версию (max+1) с данными цели, не удаляя строки."""
    store.save_version("predictor", "p1", b"v1", {})
    store.save_version("predictor", "p1", b"v2", {})
    before = len(store.list_versions("predictor", "p1"))

    store.rollback("predictor", "p1", 1)

    versions = store.list_versions("predictor", "p1")
    assert len(versions) == before + 1                 # count вырос на 1
    assert versions[-1]["version"] == 3                # version = max + 1
    assert store.load_latest("predictor", "p1") == b"v1"   # данные цели
    assert versions[-1]["metadata"]["rolled_back_to"] == 1


def test_list_versions(store: ArtifactStore) -> None:
    """list_versions отдаёт версии по возрастанию с флагами/метаданными."""
    store.save_version("predictor", "p1", b"v1", {"reason": "init"})
    store.save_version("predictor", "p1", b"v2", {"reason": "retrain"})

    versions = store.list_versions("predictor", "p1")
    assert [entry["version"] for entry in versions] == [1, 2]
    assert versions[0]["is_active"] is False
    assert versions[-1]["is_active"] is True
    assert versions[0]["metadata"]["reason"] == "init"
    assert versions[-1]["metadata"]["reason"] == "retrain"


def test_history_not_affected_by_artifact_rollback(store: ArtifactStore) -> None:
    """Старые версии не удаляются: после отката все строки на месте."""
    store.save_version("predictor", "p1", b"v1", {})
    store.save_version("predictor", "p1", b"v2", {})

    store.rollback("predictor", "p1", 1)

    # Старые данные по-прежнему читаются по своему номеру версии.
    assert store.load_at_version("predictor", "p1", 1) == b"v1"
    assert store.load_at_version("predictor", "p1", 2) == b"v2"

    versions = store.list_versions("predictor", "p1")
    assert len(versions) == 3                                   # 2 + rollback
    assert [entry["is_active"] for entry in versions] == [False, False, True]


def test_multiple_artifact_types(store: ArtifactStore) -> None:
    """Разные пары (type, id) версионируются независимо."""
    store.save_version("predictor", "p1", b"pred-v1", {})
    store.save_version("self_model", "s1", b"self-v1", {})

    assert store.load_latest("predictor", "p1") == b"pred-v1"
    assert store.load_latest("self_model", "s1") == b"self-v1"

    store.save_version("predictor", "p1", b"pred-v2", {})
    assert store.load_latest("predictor", "p1") == b"pred-v2"
    # self_model не затронут версиями predictor.
    assert store.load_latest("self_model", "s1") == b"self-v1"


def test_version_monotonic(store: ArtifactStore) -> None:
    """Версии строго монотонны, в т.ч. после отката."""
    versions = [
        store.save_version("predictor", "p1", f"v{i}".encode(), {})
        for i in range(1, 5)
    ]
    assert versions == [1, 2, 3, 4]

    # Откат создаёт версию 5, следующий save — версию 6 (монотонность держится).
    store.rollback("predictor", "p1", 2)
    assert store.save_version("predictor", "p1", b"v6", {}) == 6
