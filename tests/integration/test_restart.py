"""
tests/integration/test_restart.py

Restart-continuity tests (P0, §0.5): a new HomeostaticCore on the same DB
CONTINUES the loop instead of starting from scratch.

All tests use a live PostgreSQL (like test_state_store.py): restart is defined as
a second facade instance reading the same hc_state_versions history. Heavy
sensors are replaced by a duck-typed mock; timing that drives co-regulation uses
an explicit now_ts. hc_state_versions / hc_coregulation_log are truncated
before/after each test, so counts and ids are deterministic.

Determinism notes:
- ``budget_margin = 0.10`` is BELOW its band minimum (0.15) → F ≈ 0.25 and band
  error > 0.15 → EXPLORATION, but it is NOT a Tier-0 violation (budget_floor =
  0.05), so the mode stays EXPLORATION without flapping to PROTECTION.
- a forced ``sleep_pressure = 0.56`` (≥ full-sleep trigger 0.55) makes the medium
  tick run a full sleep, so ``metadata.slept=True`` records exist for the
  sleep-counter restore check.
"""

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any, cast

import pytest

from db_manager.db_manager import CoreDBManager
from homeostatic_core import HomeostaticCore
from homeostatic_core.types import Mode, StateVector


# Путь к живому конфигу БД (тот же, что в test_state_store.py / test_phase0_diad.py).
_DB_CONFIG = str(
    Path(__file__).resolve().parents[2] / "configs" / "postgres_config.yaml"
)


class _MockIntero:
    """Duck-typed ``InteroceptionManager``: детерминированный субстрат.

    ``replace(h, **overrides)`` перезаписывает только заданные поля и на каждом
    fast-тике возвращает одно и то же. Так субстрат «дышит» предсказуемо.
    """

    def __init__(self, **overrides: float) -> None:
        self._overrides = overrides

    def apply(self, h: StateVector, tick: int = 0) -> StateVector:
        return replace(h, **self._overrides)


def _inject_intero(core: HomeostaticCore, **overrides: float) -> None:
    """Подменяет ТОЛЬКО интероцепцию у fast-слоя (щит/контроллер — реальные)."""
    core._fast._interoception = cast(Any, _MockIntero(**overrides))


def _new_core(**overrides: float) -> HomeostaticCore:
    """Живой фасад на той же БД + детерминированная интероцепция."""
    core = HomeostaticCore(db_config=_DB_CONFIG, prod_mode=False)
    _inject_intero(core, **overrides)
    return core


# ----------------------------------------------------------------------
# Фикстуры БД
# ----------------------------------------------------------------------
@pytest.fixture(scope="module")
def db() -> CoreDBManager:
    """CoreDBManager с гарантированно применёнными миграциями."""
    manager = CoreDBManager(_DB_CONFIG)
    assert manager.ensure_schema_ready(), (
        "PostgreSQL schema is not ready: check that the database is running "
        "and configs/postgres_config.yaml / .env are correct"
    )
    return manager


@pytest.fixture()
def clean_tables(db: CoreDBManager) -> Iterator[None]:
    """Очищает историю и журнал ко-регуляции до и после теста."""

    def truncate() -> None:
        with db.connect() as conn:
            conn.execute(
                "TRUNCATE homeostatic_core.hc_state_versions RESTART IDENTITY"
            )
            conn.execute(
                "TRUNCATE homeostatic_core.hc_coregulation_log RESTART IDENTITY"
            )

    truncate()
    yield
    truncate()


# ----------------------------------------------------------------------
# 1. Проверочный сценарий: 100 тиков → рестарт → ещё 100
# ----------------------------------------------------------------------
def test_restart_continues_tick(clean_tables: None) -> None:
    """tick строго монотонен, count=200, g без разрыва на стыке рестарта."""
    core1 = _new_core(budget_margin=0.10)  # держит F>0 и режим активным
    for i in range(100):
        core1.tick(now_ts=1000.0 + i)

    assert core1._state_store.count() == 100
    record = core1._state_store.read_full_latest()
    assert record is not None
    assert record.tick == 100
    g_before = core1._gains.get_all()

    core2 = _new_core(budget_margin=0.10)  # новый инстанс на той же БД
    # Рестарт ничего не дописал и продолжил счётчик с 100.
    assert core2._state_store.count() == 100
    assert core2._tick_counter == 100
    # Вектор усилений продолжается с последнего (нет «разрыва» в g).
    assert core2._gains.get_all().to_dict() == pytest.approx(g_before.to_dict())

    for i in range(100):
        core2.tick(now_ts=2000.0 + i)

    assert core2._state_store.count() == 200
    ticks = sorted(rec.tick for rec in core2._state_store.history(limit=250))
    assert ticks == list(range(1, 201))  # строго монотонно, без дыр и дублей


# ----------------------------------------------------------------------
# 2. Усиления продолжаются (initial_gains)
# ----------------------------------------------------------------------
def test_restart_restores_gains(clean_tables: None) -> None:
    """GainSystem нового инстанса стартует с последнего записанного g."""
    core1 = _new_core(budget_margin=0.10)
    for i in range(100):
        core1.tick(now_ts=1000.0 + i)
    g1 = core1._gains.get_all()

    # g реально ушёл от дефолтов генома (свежий in-memory инстанс — эталон).
    default_g = HomeostaticCore(prod_mode=False)._gains.get_all()
    assert g1.to_dict() != pytest.approx(default_g.to_dict())

    core2 = _new_core(budget_margin=0.10)
    assert core2._gains.get_all().to_dict() == pytest.approx(g1.to_dict())


# ----------------------------------------------------------------------
# 3. Режим и гистерезис восстанавливаются
# ----------------------------------------------------------------------
def test_restart_restores_mode_hysteresis(clean_tables: None) -> None:
    """Режим (EXPLORATION) восстанавливается, а не сбрасывается в STABILITY."""
    core1 = _new_core(budget_margin=0.10)  # band error 0.25 → EXPLORATION
    for i in range(5):
        core1.tick(now_ts=1000.0 + i)
    mode_before = core1.get_mode()
    assert mode_before is Mode.EXPLORATION  # не дефолт STABILITY → доказывает restore

    core2 = _new_core(budget_margin=0.10)
    assert core2._modes.current() is mode_before
    assert core2.get_mode() is mode_before

    # Первый тик не «схлопывает» режим: условие держится, гистерезис не нужен.
    core2.tick(now_ts=2000.0)
    assert core2.get_mode() is mode_before



# ----------------------------------------------------------------------
# 4. Sleep-счётчики восстанавливаются из metadata.slept=True
# ----------------------------------------------------------------------
def test_restart_restores_sleep_counters(clean_tables: None) -> None:
    """ticks_since_last_sleep / sp_at_last_sleep восстанавливаются, а не 0."""
    core1 = _new_core()
    # Форсируем полный сон: давление сна ≥ порога 0.55.
    core1._fast._interoception = cast(Any, _MockIntero(sleep_pressure=0.56))
    for i in range(3):
        core1.tick(now_ts=1000.0 + i)
    # Убираем форс: сон больше не срабатывает, копятся тики с последнего сна.
    core1._fast._interoception = cast(Any, _MockIntero())
    for i in range(3, 7):
        core1.tick(now_ts=1000.0 + i)

    slept = [
        rec
        for rec in core1._state_store.history(limit=50)
        if (rec.metadata or {}).get("slept") is True
    ]
    assert slept, "форсированный сон должен был записать metadata.slept=True"
    # Последний сон раньше хвоста → счётчик тиков после сна > 0.
    assert core1._medium._ticks_since_last_sleep > 0
    assert core1._medium._sp_at_last_sleep > 0.0

    core2 = _new_core()
    assert (
        core2._medium._ticks_since_last_sleep
        == core1._medium._ticks_since_last_sleep
    )
    assert core2._medium._sp_at_last_sleep == pytest.approx(
        core1._medium._sp_at_last_sleep
    )


# ----------------------------------------------------------------------
# 5. Каналы ко-регуляции восстанавливаются из V007 (live PG)
# ----------------------------------------------------------------------
def test_restart_restores_coreg_channels(clean_tables: None) -> None:
    """trust/separation/proximity/is_active каналов восстанавливаются из V007."""
    core1 = _new_core()
    core1.register_caregiver("cg_a", reliability=0.7)
    core1.register_caregiver("cg_b", reliability=0.9)
    # Время идёт (dt=10s): separation растёт, proximity падает.
    for i in range(20):
        core1.tick(now_ts=1000.0 + 10.0 * i)
    # cg_b отключаем — проверим восстановление is_active из event.
    core1.notify_separation("cg_b")

    ch_a = core1._coreg._channels["cg_a"]
    a_trust, a_sep, a_prox = ch_a.trust, ch_a.separation, ch_a.proximity
    # Пишем ПЕР-КАНАЛЬНЫЕ снимки в журнал ко-регуляции (V007).
    state = core1.get_state()
    core1._coreg.log_event(core1._db, core1._tick_counter, "cg_a", "contact", state)
    core1._coreg.log_event(core1._db, core1._tick_counter, "cg_b", "separation", state)

    core2 = _new_core()
    restored_a = core2._coreg._channels["cg_a"]
    restored_b = core2._coreg._channels["cg_b"]
    assert restored_a.trust == pytest.approx(a_trust)
    assert restored_a.separation == pytest.approx(a_sep)
    assert restored_a.proximity == pytest.approx(a_prox)
    assert restored_a.is_active is True
    assert restored_b.is_active is False



# ----------------------------------------------------------------------
# 6. Восстановление НЕ пишет в историю
# ----------------------------------------------------------------------
def test_restart_does_not_write_history(clean_tables: None) -> None:
    """Конструктор нового инстанса ничего не дописывает; первый тик → +1."""
    core1 = _new_core(budget_margin=0.10)
    for i in range(100):
        core1.tick(now_ts=1000.0 + i)
    assert core1._state_store.count() == 100

    core2 = _new_core(budget_margin=0.10)
    assert core2._state_store.count() == 100  # рестарт молчаливый

    core2.tick(now_ts=2000.0)
    assert core2._state_store.count() == 101


# ----------------------------------------------------------------------
# 7. Нет спайка бдительности: _last_F восстановлен
# ----------------------------------------------------------------------
def test_restart_no_arousal_spike(clean_tables: None) -> None:
    """_last_F восстановлен → S_t = |F_t − F_prev|, а не полный F."""
    core1 = _new_core(budget_margin=0.10)  # F ≈ 0.25, устойчиво > 0
    for i in range(50):
        core1.tick(now_ts=1000.0 + i)
    f_before = core1._controller._last_F
    assert f_before > 0.0  # иначе тест тривиален

    core2 = _new_core(budget_margin=0.10)
    # Ключ: прошлая F перенесена (не 0.0). Без восстановления первый тик дал бы
    # S_t = |F_t − 0| = полный F и поднял бы arousal_gain (спайк).
    assert core2._controller._last_F == pytest.approx(f_before)

    core2.tick(now_ts=2000.0)
    f_after = core2._controller._last_F
    # Реальная неожиданность первого тика (от восстановленной F_prev) меньше
    # полного F — то есть F_prev действительно вычтен.
    assert abs(f_after - f_before) < f_after


# ----------------------------------------------------------------------
# 8. Daemon-путь: счётчик координатора продолжается, а не начинается с 1
# ----------------------------------------------------------------------
def test_restart_restores_coordinator_tick(clean_tables: None) -> None:
    """Счётчик координатора (start/stop) и его medium-шаг продолжают рестарт.

    Координатор ведёт СВОЙ счётчик ``_tick``, отдельный от фасадного. Без
    восстановления daemon-режим после рестарта писал бы tick с 1 вместо
    ``record.tick + 1`` — контур «начинался заново» в фоне (§0.5).
    """
    core1 = _new_core(budget_margin=0.10)
    for i in range(10):
        core1.tick(now_ts=1000.0 + i)
    assert core1._state_store.count() == 10

    core2 = _new_core(budget_margin=0.10)  # «рестарт»
    # Счётчик координатора восстановлен к номеру последней записи, а не 0.
    assert core2._coordinator._tick == 10

    # Синхронный medium-шаг координатора (тот же код, что зовёт daemon-поток)
    # пишет следующий тик, а не начинает с 1.
    core2._coordinator._medium_tick_once()
    record = core2._state_store.read_full_latest()
    assert record is not None
    assert record.tick == 11


# ----------------------------------------------------------------------
# 9. PE-каналы продолжаются с последней записи, а не с 0
# ----------------------------------------------------------------------
def test_restart_restores_pe_channels(clean_tables: None) -> None:
    """Раздельные PE_user/PE_world восстанавливаются из последней записи (§0.8)."""
    core1 = _new_core(budget_margin=0.10)
    # Внешние наблюдения → ненулевые PE-каналы (иначе тест тривиален).
    core1.observe(0.1, "user", "factual")
    core1.observe(0.9, "user", "factual")
    core1.observe(0.2, "internet", "factual")
    core1.observe(0.8, "internet", "factual")
    for i in range(5):
        core1.tick(now_ts=1000.0 + i)

    pe1 = core1.get_prediction_errors()
    assert pe1.pe_user > 0.0 and pe1.pe_world > 0.0

    core2 = _new_core(budget_margin=0.10)  # «рестарт»
    pe2 = core2.get_prediction_errors()
    assert pe2.pe_user == pytest.approx(pe1.pe_user)
    assert pe2.pe_world == pytest.approx(pe1.pe_world)
    # Контроллер тоже видит восстановленные PE (PE-бонус G(a) непрерывен).
    assert core2._controller._pe_user == pytest.approx(pe1.pe_user)
    assert core2._controller._pe_world == pytest.approx(pe1.pe_world)

    # Следующая запись medium несёт восстановленный PE, а не (0,0).
    core2.tick(now_ts=2000.0)
    record = core2._state_store.read_full_latest()
    assert record is not None
    assert record.pe.pe_user == pytest.approx(pe1.pe_user)
    assert record.pe.pe_world == pytest.approx(pe1.pe_world)

