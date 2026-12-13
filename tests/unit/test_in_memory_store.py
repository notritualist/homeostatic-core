"""
tests/unit/test_in_memory_store.py

Unit tests for the DB-free ``_InMemoryStateStore`` (facade helper, stage 0.10c).

The facade exposes this lightweight append-only store when ``db_config=None``.
It mirrors the StateStore contract used by the layers: write, read_full_latest,
read_latest, read_at, history, count and rollback. These tests cover the paths
that the integration tests do not touch: read_latest, read_at, history ordering,
count and the append-only debug rollback (the production rollback guard is also
checked by test_phase0_diad.test_rollback_forbidden_in_prod).
"""

import pytest

from homeostatic_core import _InMemoryStateStore
from homeostatic_core.errors import ReadOnlyError, StorageError
from homeostatic_core.types import (
    GainVector,
    Mode,
    PredictionError,
    StateVector,
    Valence,
    ValenceLabel,
)


def _write(store, tick: int, h: StateVector | None = None) -> int:
    """Дописывает версию с разумными значениями по умолчанию."""
    return store.write(
        tick=tick,
        h=StateVector() if h is None else h,
        g=GainVector(),
        F_t=0.5,
        valence=Valence(0.0, ValenceLabel.NEUTRAL),
        mode=Mode.STABILITY,
        pe=PredictionError(),
        event_type="medium",
    )


def test_write_and_read_full_latest() -> None:
    """Пустой журнал → None; после write последняя запись несёт ту же h."""
    store = _InMemoryStateStore(prod_mode=False)
    assert store.read_full_latest() is None

    vid = _write(store, 1, h=StateVector(intero_cpu_load=0.3))
    latest = store.read_full_latest()
    assert latest is not None
    assert latest.id == vid
    assert latest.h.intero_cpu_load == pytest.approx(0.3)


def test_read_latest_returns_id_and_h() -> None:
    """read_latest отдаёт (id, h) последней записи; пустой журнал → None."""
    store = _InMemoryStateStore(prod_mode=False)
    assert store.read_latest() is None

    vid = _write(store, 1, h=StateVector(sigma_self=0.42))
    pair = store.read_latest()
    assert pair is not None
    assert pair[0] == vid
    assert pair[1].sigma_self == pytest.approx(0.42)


def test_read_at_and_missing() -> None:
    """read_at читает версию по id; отсутствующая — None."""
    store = _InMemoryStateStore(prod_mode=False)
    first = _write(store, 1, h=StateVector(intero_cpu_load=0.1))
    second = _write(store, 2, h=StateVector(intero_cpu_load=0.9))

    first_h = store.read_at(first)
    second_h = store.read_at(second)
    assert first_h is not None
    assert second_h is not None
    assert first_h.intero_cpu_load == pytest.approx(0.1)
    assert second_h.intero_cpu_load == pytest.approx(0.9)
    assert store.read_at(999) is None


def test_history_order_and_limit() -> None:
    """history() отдаёт новые записи первыми, уважает limit и отвергает limit<=0."""
    store = _InMemoryStateStore(prod_mode=False)
    ids = [_write(store, tick) for tick in (1, 2, 3)]

    records = store.history(limit=2)
    assert [r.id for r in records] == [ids[2], ids[1]]  # новые первыми
    with pytest.raises(ValueError):
        store.history(limit=0)


def test_count() -> None:
    """count() считает все записи журнала."""
    store = _InMemoryStateStore(prod_mode=False)
    assert store.count() == 0
    _write(store, 1)
    _write(store, 2)
    assert store.count() == 2


def test_pe_defaults_to_zero_when_none() -> None:
    """write(pe=None) сохраняет PredictionError(0.0, 0.0), а не None."""
    store = _InMemoryStateStore(prod_mode=False)
    store.write(
        tick=1,
        h=StateVector(),
        g=GainVector(),
        F_t=0.0,
        valence=Valence(0.0, ValenceLabel.NEUTRAL),
        mode=Mode.STABILITY,
        pe=None,
        event_type="medium",
    )
    latest = store.read_full_latest()
    assert latest is not None
    assert latest.pe == PredictionError(0.0, 0.0)


def test_rollback_debug_is_append_only() -> None:
    """Debug-rollback дописывает НОВУЮ версию с состоянием цели, историю не трогает."""
    store = _InMemoryStateStore(prod_mode=False)
    first_h = StateVector(intero_cpu_load=0.2)
    second_h = StateVector(intero_cpu_load=0.7)
    first_id = _write(store, 1, h=first_h)
    second_id = _write(store, 2, h=second_h)

    restored = store.rollback(first_id)

    assert restored == first_h
    assert store.count() == 3  # старая история сохранена, добавлена новая версия
    latest = store.read_full_latest()
    assert latest is not None
    assert latest.tick == 3
    assert latest.event_type == "rollback"
    assert latest.parent_id == second_id
    assert latest.metadata == {"rolled_back_to": first_id, "previous_tip": second_id}


def test_rollback_forbidden_in_prod() -> None:
    """В боевом режиме rollback бросает ReadOnlyError (история необратима, §0.5)."""
    store = _InMemoryStateStore(prod_mode=True)
    _write(store, 1)
    with pytest.raises(ReadOnlyError):
        store.rollback(1)


def test_rollback_missing_target_raises() -> None:
    """Rollback несуществующей версии — StorageError (мутирующее намерение)."""
    store = _InMemoryStateStore(prod_mode=False)
    _write(store, 1)
    with pytest.raises(StorageError):
        store.rollback(999)
