"""
scripts/check_restart.py

Manual restart-continuity checker (§0.5) with console output.

The living loop must CONTINUE from the latest DB state, not be born again on
every restart. This script exercises two independent scenarios against the live
PostgreSQL history and prints a PASS/FAIL line for every restored piece of the
latest loop state:

  A) manual ``tick()`` path: 10 medium ticks -> "restart" (a new
     ``HomeostaticCore`` on the same DB) -> 1 more tick. Verifies that the tick
     number continues (11, not 1) and that gains, mode, last_F and the two
     separate PE channels (pe_user/pe_world) are restored, not reset;

  B) daemon ``start()`` / ``stop()`` path: the ``LayerCoordinator`` owns its OWN
     tick counter (separate from the facade counter), so this scenario catches
     the "background restart starts at tick=1" bug. A fresh instance must have
     ``coordinator._tick`` equal to the last record tick, and its next medium
     step must append ``tick = last + 1`` (never restart from 1).

The script truncates ``hc_state_versions`` and ``hc_coregulation_log`` before
and after each scenario, so it is a DEVELOPMENT tool (like the integration test
fixtures), not a production migration. Sensors are replaced by a deterministic
mock substrate so the run is reproducible.

Usage:
    python scripts/check_restart.py
"""

import logging
import sys
import time
from dataclasses import replace
from pathlib import Path
from typing import Any, cast

# Запуск без установки пакета: добавляем src в sys.path (editable тоже работает).
SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from db_manager.db_manager import CoreDBManager  # noqa: E402  (после правки sys.path)
from homeostatic_core import HomeostaticCore  # noqa: E402
from homeostatic_core.types import StateVector  # noqa: E402

__version__ = "1.0.0"
__description__ = "Restart-continuity checker: verifies the loop continues from the latest DB state"

# Логгер для модуля
logger = logging.getLogger(__name__)

# Путь к живому конфигу БД (тот же, что в интеграционных тестах).
_DB_CONFIG = str(
    Path(__file__).resolve().parents[1] / "configs" / "postgres_config.yaml"
)

# Допуск сравнения float-полей состояния (усиления/F/PE пишутся как REAL).
_TOL = 1e-9


class _MockIntero:
    """Duck-typed ``InteroceptionManager``: детерминированный субстрат.

    ``apply(h, **overrides)`` перезаписывает только заданные поля и на каждом
    тике возвращает одно и то же — так проверка не зависит от реальных датчиков.
    """

    def __init__(self, **overrides: float) -> None:
        self._overrides = overrides

    def apply(self, h: StateVector, tick: int = 0) -> StateVector:
        return replace(h, **self._overrides)


def _inject_intero(core: HomeostaticCore, **overrides: float) -> None:
    """Подменяет ТОЛЬКО интероцепцию у fast-слоя (щит/контроллер — реальные)."""
    core._fast._interoception = cast(Any, _MockIntero(**overrides))


def _truncate(db: CoreDBManager) -> None:
    """Очищает историю и журнал ко-регуляции до/после сценария."""
    with db.connect() as conn:
        conn.execute("TRUNCATE homeostatic_core.hc_state_versions RESTART IDENTITY")
        conn.execute("TRUNCATE homeostatic_core.hc_coregulation_log RESTART IDENTITY")


def _latest_tick(core: HomeostaticCore) -> int:
    """Номер тика последней записи журнала (0 для пустой истории)."""
    record = core._state_store.read_full_latest()
    return 0 if record is None else int(record.tick)


def _wait_for_ticks(core: HomeostaticCore, target_count: int, timeout: float) -> bool:
    """Ждёт, пока в истории не появится ``target_count`` записей (опрос, без флаки)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if core._state_store.count() >= target_count:
            return True
        time.sleep(0.05)
    return False


def _close(left: dict[str, float], right: dict[str, float]) -> bool:
    """Поэлементное сравнение двух словарей float с допуском ``_TOL``."""
    return all(abs(left[key] - right[key]) <= _TOL for key in left)


def _report(name: str, ok: bool, detail: str) -> bool:
    """Печатает одну строку PASS/FAIL и возвращает флаг ``ok``."""
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    return ok


# ----------------------------------------------------------------------
# Сценарий A: ручной tick() — 10 тиков → рестарт → проверки
# ----------------------------------------------------------------------
def _scenario_manual(db: CoreDBManager) -> bool:
    """Ручной путь: непрерывность tick/gains/mode/F/PE после рестарта."""
    print("\n--- Scenario A: manual tick() restart ---")
    _truncate(db)
    core1 = HomeostaticCore(db_config=_DB_CONFIG, prod_mode=False)
    _inject_intero(core1, budget_margin=0.10)  # F>0, режим активен, не Tier 0

    # Внешние наблюдения до тиков → у PE_user и PE_world ненулевые значения,
    # чтобы восстановление каналов было проверяемым (§0.8).
    for _ in range(3):
        core1.observe(0.1, "user", "factual")
        core1.observe(0.9, "user", "factual")
        core1.observe(0.2, "internet", "factual")
        core1.observe(0.8, "internet", "factual")

    for index in range(10):
        core1.tick(now_ts=1000.0 + index)

    record1 = core1._state_store.read_full_latest()
    assert record1 is not None
    tick1 = int(record1.tick)
    g1 = core1._gains.get_all()
    mode1 = core1.get_mode()
    # F_t и pe_* хранятся как REAL (float32): эталон восстановления — именно
    # персистентные значения записи (сравнивать с in-memory double нельзя).
    f1 = float(record1.F_t)
    pe1 = record1.pe
    print(
        f"  core1: last tick={tick1}, mode={mode1.value}, F={f1:.4f}, "
        f"pe=({pe1.pe_user:.4f},{pe1.pe_world:.4f}), "
        f"g1={g1.sensory_precision:.4f}"
    )

    # «Рестарт»: новый инстанс на той же БД, ничего не дописывает.
    core2 = HomeostaticCore(db_config=_DB_CONFIG, prod_mode=False)
    _inject_intero(core2, budget_margin=0.10)

    ok_tick = _report(
        "facade tick counter",
        core2._tick_counter == tick1,
        f"_tick_counter={core2._tick_counter} (expected {tick1})",
    )
    ok_coord = _report(
        "coordinator tick counter",
        core2._coordinator._tick == tick1,
        f"coordinator._tick={core2._coordinator._tick} (expected {tick1})",
    )
    ok_gains = _report(
        "gains g_t",
        _close(g1.to_dict(), core2._gains.get_all().to_dict()),
        f"g5 {g1.threat_gain:.4f} -> {core2._gains.get_all().threat_gain:.4f}",
    )
    ok_mode = _report(
        "mode",
        core2.get_mode() == mode1,
        f"{mode1.value} -> {core2.get_mode().value}",
    )
    ok_f = _report(
        "last free energy F",
        abs(core2._controller._last_F - f1) <= _TOL,
        f"{f1:.4f} -> {core2._controller._last_F:.4f}",
    )
    pe2 = core2.get_prediction_errors()
    ok_pe = _report(
        "PE user/world channels",
        abs(pe2.pe_user - pe1.pe_user) <= _TOL
        and abs(pe2.pe_world - pe1.pe_world) <= _TOL,
        f"({pe1.pe_user:.4f},{pe1.pe_world:.4f}) -> "
        f"({pe2.pe_user:.4f},{pe2.pe_world:.4f})",
    )

    # Первый тик после рестарта продолжает нумерацию, а не начинает с 1.
    core2.tick(now_ts=2000.0)
    tick2 = _latest_tick(core2)
    ok_cont = _report(
        "tick continues (not restarted)",
        tick2 == tick1 + 1,
        f"last tick={tick2} (expected {tick1 + 1})",
    )

    return all([ok_tick, ok_coord, ok_gains, ok_mode, ok_f, ok_pe, ok_cont])


# ----------------------------------------------------------------------
# Сценарий B: daemon start()/stop() — проверка счётчика координатора
# ----------------------------------------------------------------------
def _scenario_daemon(db: CoreDBManager) -> bool:
    """Автономный путь: счётчик тиков координатора продолжается после рестарта."""
    print("\n--- Scenario B: daemon start()/stop() restart ---")
    _truncate(db)

    # Первый запуск: ~2 medium-тика в фоне, затем остановка.
    core1 = HomeostaticCore(db_config=_DB_CONFIG, prod_mode=False)
    _inject_intero(core1, budget_margin=0.10)
    start_count = core1._state_store.count()
    core1.start()
    try:
        _wait_for_ticks(core1, start_count + 2, timeout=20.0)
    finally:
        core1.stop()
    tick1 = _latest_tick(core1)
    print(f"  core1 (daemon): last tick={tick1}, count={core1._state_store.count()}")

    # «Рестарт»: новый инстанс должен поднять счётчик координатора к tick1.
    core2 = HomeostaticCore(db_config=_DB_CONFIG, prod_mode=False)
    _inject_intero(core2, budget_margin=0.10)
    ok_coord = _report(
        "coordinator tick counter (daemon)",
        core2._coordinator._tick == tick1,
        f"coordinator._tick={core2._coordinator._tick} (expected {tick1})",
    )

    # Второй запуск: medium-шаг должен писать tick > tick1 (не сбрасываться в 1).
    start_count = core2._state_store.count()
    core2.start()
    try:
        _wait_for_ticks(core2, start_count + 1, timeout=20.0)
    finally:
        core2.stop()
    tick2 = _latest_tick(core2)
    ok_cont = _report(
        "daemon tick continues (not restarted)",
        tick2 > tick1,
        f"last tick {tick1} -> {tick2} (must not restart at 1)",
    )

    return all([ok_coord, ok_cont])


def main() -> int:
    """Точка входа: гоняет оба сценария и печатает итоговый PASS/FAIL."""
    logging.basicConfig(
        level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s"
    )
    print("homeostatic-core — restart continuity check (§0.5)")
    print("=" * 72)

    db = CoreDBManager(_DB_CONFIG)
    if not db.ensure_schema_ready():
        print("DB schema is not ready: check .env / configs/postgres_config.yaml")
        return 1

    try:
        ok_manual = _scenario_manual(db)
        ok_daemon = _scenario_daemon(db)
    finally:
        _truncate(db)

    print("=" * 72)
    if ok_manual and ok_daemon:
        print("RESULT: PASS — the loop continues from the latest DB state after restart")
        return 0
    print("RESULT: FAIL — the loop does not fully continue after restart")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())

