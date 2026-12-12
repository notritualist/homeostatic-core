"""
tests/unit/test_state_store.py

Unit tests for the Phase 0.4 append-only state store.
The tests use a live PostgreSQL through CoreDBManager and fail (do not
skip) when the database is unavailable. Before and after every test the
history table is truncated, so counts and parent chains are deterministic.
Do not run this file concurrently with another pytest process against the
same database: both processes truncate the shared table and will corrupt
each other's expectations.
"""

from collections.abc import Iterator
from typing import Any

import pytest

from db_manager.db_manager import CoreDBManager
from homeostatic_core.errors import ReadOnlyError, StorageError
from homeostatic_core.state_store import StateRecord, StateStore
from homeostatic_core.types import (
    GainVector,
    Mode,
    PredictionError,
    StateVector,
    Valence,
    ValenceLabel,
)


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
def clean_state_versions(db: CoreDBManager) -> Iterator[None]:
    """Очищает историю до и после каждого теста.

    На hc_state_versions есть только самоссылающийся FK parent_id,
    внешних ссылок нет, поэтому TRUNCATE без CASCADE разрешён.
    RESTART IDENTITY сбрасывает BIGSERIAL, чтобы id в тестах были
    предсказуемыми. Очистка после теста оставляет dev-БД пустой.
    """

    def truncate() -> None:
        with db.connect() as conn:
            conn.execute(
                "TRUNCATE homeostatic_core.hc_state_versions RESTART IDENTITY"
            )

    truncate()
    yield
    truncate()


@pytest.fixture()
def store_prod(db: CoreDBManager, clean_state_versions: None) -> StateStore:
    """Боевой режим: rollback запрещён."""
    return StateStore(db, prod_mode=True)


@pytest.fixture()
def store_debug(db: CoreDBManager, clean_state_versions: None) -> StateStore:
    """Отладочный режим: rollback разрешён."""
    return StateStore(db, prod_mode=False)


def _write(
    store: StateStore,
    tick: int,
    *,
    h: StateVector | None = None,
    g: GainVector | None = None,
    valence: Valence | None = None,
    mode: Mode = Mode.STABILITY,
    pe: PredictionError | None = None,
    event_type: str = "medium_tick",
    metadata: dict[str, Any] | None = None,
    F_t: float = 0.5,
) -> int:
    """Пишет версию с разумными значениями по умолчанию."""
    return store.write(
        tick=tick,
        h=StateVector() if h is None else h,
        g=GainVector() if g is None else g,
        F_t=F_t,
        valence=Valence(0.0, ValenceLabel.NEUTRAL) if valence is None else valence,
        mode=mode,
        pe=PredictionError() if pe is None else pe,
        event_type=event_type,
        metadata=metadata,
    )


def test_write_read_latest(store_prod: StateStore) -> None:
    """Записанная версия читается как последняя с теми же значениями."""
    h = StateVector(intero_cpu_load=0.25, sigma_self=0.8)
    valence = Valence(0.4, ValenceLabel.POSITIVE)

    version_id = _write(
        store_prod,
        tick=10,
        h=h,
        valence=valence,
        F_t=1.5,
    )

    latest = store_prod.read_latest()
    assert latest is not None
    assert latest[0] == version_id
    assert latest[1] == h

    record = store_prod.read_full_latest()
    assert isinstance(record, StateRecord)
    assert record is not None
    assert record.F_t == pytest.approx(1.5)
    assert record.valence == valence
    assert record.mode is Mode.STABILITY
    assert record.event_type == "medium_tick"


def test_read_at_version(store_prod: StateStore) -> None:
    """Состояние читается по конкретному id, а отсутствующий id даёт None."""
    first = StateVector(intero_cpu_load=0.1)
    second = StateVector(intero_cpu_load=0.9)
    first_id = _write(store_prod, tick=1, h=first)
    second_id = _write(store_prod, tick=2, h=second)

    assert store_prod.read_at(first_id) == first
    assert store_prod.read_at(second_id) == second
    assert store_prod.read_at(999_999) is None


def test_rollback_forbidden_in_prod(store_prod: StateStore) -> None:
    """В боевом режиме rollback падает с ReadOnlyError и не меняет историю."""
    version_id = _write(store_prod, tick=1)
    before = store_prod.count()

    with pytest.raises(
        ReadOnlyError,
        match="rollback forbidden in production: history is irreversible",
    ):
        store_prod.rollback(version_id)

    assert store_prod.count() == before


def test_rollback_works_in_debug(store_debug: StateStore) -> None:
    """В debug rollback дописывает новую версию с состоянием цели."""
    first_h = StateVector(intero_cpu_load=0.2)
    second_h = StateVector(intero_cpu_load=0.7)
    first_id = _write(store_debug, tick=1, h=first_h)
    second_id = _write(store_debug, tick=2, h=second_h)

    restored = store_debug.rollback(first_id)

    assert restored == first_h
    assert store_debug.count() == 3

    latest = store_debug.read_full_latest()
    assert latest is not None
    assert latest.tick == 3
    assert latest.event_type == "rollback"
    assert latest.parent_id == second_id
    assert latest.metadata is not None
    assert latest.metadata == {
        "rolled_back_to": first_id,
        "previous_tip": second_id,
    }
    # Аудиторское поле и фактический родитель обязаны совпадать.
    assert latest.metadata["previous_tip"] == latest.parent_id

    latest_pair = store_debug.read_latest()
    assert latest_pair is not None
    assert latest_pair[1] == first_h


def test_rollback_nonexistent_raises(store_debug: StateStore) -> None:
    """Rollback несуществующей версии — StorageError, история не меняется."""
    _write(store_debug, tick=1)
    before = store_debug.count()

    with pytest.raises(StorageError, match="state version not found: 999999"):
        store_debug.rollback(999_999)

    assert store_debug.count() == before


def test_parent_chain(store_debug: StateStore) -> None:
    """Цепь parent_id линейна и после append-only отката."""
    ids = [_write(store_debug, tick=tick) for tick in (1, 2, 3)]

    store_debug.rollback(ids[1])

    records = store_debug.history(limit=10)
    assert len(records) == 4

    newest = records[0]
    assert newest.event_type == "rollback"
    # Откат ссылается на прежний хвост цепи, а не на целевую версию.
    assert newest.parent_id == ids[2]

    chronological = list(reversed(records))
    assert chronological[0].parent_id is None
    for previous, current in zip(chronological, chronological[1:]):
        assert current.parent_id == previous.id


def test_valence_stored_and_queryable(store_prod: StateStore) -> None:
    """Валентность сохраняется и фильтруется по метке."""
    _write(
        store_prod,
        tick=1,
        valence=Valence(0.8, ValenceLabel.POSITIVE),
    )
    _write(
        store_prod,
        tick=2,
        valence=Valence(-0.6, ValenceLabel.NEGATIVE),
    )
    _write(
        store_prod,
        tick=3,
        valence=Valence(0.0, ValenceLabel.NEUTRAL),
    )

    negative = store_prod.by_valence(ValenceLabel.NEGATIVE)
    assert len(negative) == 1
    assert negative[0].valence.scalar == pytest.approx(-0.6)
    assert negative[0].valence.label is ValenceLabel.NEGATIVE

    positive = store_prod.by_valence("positive")
    assert len(positive) == 1
    assert positive[0].valence.label is ValenceLabel.POSITIVE

    with pytest.raises(ValueError, match="Unknown valence label"):
        store_prod.by_valence("bad")


def test_gains_stored(store_prod: StateStore) -> None:
    """Все семь gains сохраняются и читаются без потерь."""
    gains = GainVector(
        sensory_precision=0.11,
        action_precision=0.22,
        arousal_gain=0.33,
        inhibition_gain=0.44,
        threat_gain=0.55,
        affiliation_gain=0.66,
        exploration_gain=0.77,
    )
    _write(store_prod, tick=1, g=gains)

    record = store_prod.read_full_latest()
    assert record is not None
    assert record.g == gains


def test_pe_stored_and_readable(store_prod: StateStore) -> None:
    """pe_user и pe_world пишутся и читаются как раздельные каналы."""
    _write(
        store_prod,
        tick=1,
        pe=PredictionError(pe_user=0.25, pe_world=0.75),
    )

    record = store_prod.read_full_latest()
    assert record is not None
    assert record.pe.pe_user == pytest.approx(0.25)
    assert record.pe.pe_world == pytest.approx(0.75)


def test_history_order(store_prod: StateStore) -> None:
    """history() отдаёт новые записи первыми и уважает limit."""
    ids = [_write(store_prod, tick=tick) for tick in (1, 2, 3)]

    records = store_prod.history(limit=2)
    assert [record.id for record in records] == [ids[2], ids[1]]


def test_count(store_prod: StateStore) -> None:
    """count() считает все записи истории."""
    assert store_prod.count() == 0

    _write(store_prod, tick=1)
    _write(store_prod, tick=2)

    assert store_prod.count() == 2


def test_metadata_roundtrip(store_prod: StateStore) -> None:
    """metadata проходит через JSONB туда и обратно без потерь."""
    metadata = {
        "source": "unit_test",
        "nested": {"values": [1, 2, 3], "flag": True},
        "note": None,
    }
    _write(store_prod, tick=1, metadata=metadata)

    record = store_prod.read_full_latest()
    assert record is not None
    assert record.metadata == metadata


def test_default_prod_mode_is_true(db: CoreDBManager) -> None:
    """По умолчанию StateStore работает в боевом режиме."""
    store = StateStore(db)
    assert store.prod_mode is True


def test_pe_defaults_to_zero(store_prod: StateStore) -> None:
    """При пустом PredictionError обе колонки PE равны нулю."""
    _write(store_prod, tick=1, pe=PredictionError())

    record = store_prod.read_full_latest()
    assert record is not None
    assert record.pe.pe_user == 0.0
    assert record.pe.pe_world == 0.0

