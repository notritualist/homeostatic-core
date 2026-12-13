"""
src/homeostatic_core/layers/coordinator.py

Layer coordinator: schedules the fast/medium/slow threads (phase 0.10b).

LayerCoordinator owns the three layer threads and the shared state store. The
layers never call each other; the coordinator composes them:

  * fast thread   -> keeps a fresh interoception snapshot in a thread-safe slot
    (fast.tick). It does NOT write to the store: the fast result is a transient
    input, not a state version;
  * medium thread -> reads the fresh snapshot, runs medium.tick(h) and appends
    the consolidated state (F/gains/mode/action/sleep_pressure) to the store;
  * slow thread   -> reads the current mode from the store and runs slow.tick
    (sleep cycle + sleep_pressure relief).

The fast interval depends on the mode only (§0.6): base / layer_multiplier(mode),
via GainSystem.get_fast_interval; arousal_gain never affects it. start() spawns
three daemon threads; stop() signals one shared Event and joins each thread with
a timeout, so a stuck worker cannot keep the test session alive. All thread loops
wait through Event.wait(timeout) (not time.sleep), so stop() is instant even for
the 600 s slow layer.
"""

__version__ = "1.1.0"
__description__ = "Coordinator: fast/medium/slow threads over the state store with restart tick restore"

import logging
import threading
import time
from typing import TYPE_CHECKING, Optional, cast

from homeostatic_core.types import Mode, StateVector

if TYPE_CHECKING:  # Импорт только для подсказок типов, чтобы не тянуть psycopg.
    from homeostatic_core.coregulation import CoregulationManager
    from homeostatic_core.gains import GainSystem
    from homeostatic_core.genome_registry import GenomeRegistry
    from homeostatic_core.modes import ModeSystem
    from homeostatic_core.state_store import StateStore

    from .fast_layer import FastLayer
    from .medium_layer import MediumLayer
    from .slow_layer import SlowLayer


# Логгер для модуля
logger = logging.getLogger(__name__)


class LayerCoordinator:
    """Координатор трёх слоёв на потоках (§0.6, этап 0.10b).

    Зависимости для расчёта интервалов:
    - ``genome`` — базовые интервалы из ``tier_1.layers`` (fast/medium/slow);
    - ``modes``  — множитель fast-тика по режиму (``layer_schedule``);
    - ``gains``  — ``get_fast_interval(base, multiplier)`` (деление, без arousal).

    Поля ``_fresh_h`` (свежая интероцепция от fast-потока) и ``_tick``
    (монотонный счётчик) разделяются потоками под ``_lock``.
    """

    def __init__(
        self,
        fast: "FastLayer",
        medium: "MediumLayer",
        slow: "SlowLayer",
        state_store: "StateStore",
        genome: "GenomeRegistry",
        gains: "GainSystem",
        modes: "ModeSystem",
        coreg: "CoregulationManager",
    ) -> None:
        """Сохраняет слои, журнал и зависимости планировщика."""
        self._fast = fast
        self._medium = medium
        self._slow = slow
        self._state_store = state_store
        self._genome = genome
        self._gains = gains
        self._modes = modes
        # Ко-регуляция: продвигается на medium-тике (принцип #17), как в ручном tick().
        self._coreg = coreg

        layers = genome.get_layer_params()
        self._fast_base_ms = float(layers["fast_interval_ms"])
        self._medium_interval_s = float(layers["medium_interval_ms"]) / 1000.0
        self._slow_interval_s = float(layers["slow_interval_ms"]) / 1000.0

        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._threads: list[threading.Thread] = []
        self._fresh_h: Optional[StateVector] = None
        self._tick = 0

    # ------------------------------------------------------------------
    # Интервал fast-тика: только режим, arousal не участвует (§0.6)
    # ------------------------------------------------------------------
    def fast_interval_ms(self, mode: Mode) -> float:
        """fast_interval = база / множитель режима (§0.6, §4.3).

        Использует общий GainSystem.get_fast_interval (деление). arousal_gain
        на частоту fast НЕ влияет — только на learning rate (§4.3).
        """
        multiplier = float(cast(float, self._modes.layer_schedule(mode)["fast"]))
        return self._gains.get_fast_interval(self._fast_base_ms, multiplier)

    # ------------------------------------------------------------------
    # Внутренние помощники
    # ------------------------------------------------------------------
    def _current_mode(self) -> Mode:
        """Текущий режим из журнала (medium пишет mode каждый тик)."""
        record = self._state_store.read_full_latest()
        return record.mode if record is not None else Mode.STABILITY

    def _next_tick(self) -> int:
        """Монотонно увеличивает и возвращает номер тика (потокобезопасно)."""
        with self._lock:
            self._tick += 1
            return self._tick

    # ------------------------------------------------------------------
    # Восстановление состояния (рестарт: продолжение контура, §0.5)
    # ------------------------------------------------------------------
    def restore_tick(self, tick: int) -> None:
        """Восстанавливает монотонный счётчик тиков после рестарта (§0.5).

        У координатора СВОЙ счётчик ``_tick`` (потоки fast/medium/slow зовут
        ``_next_tick``), отдельный от фасадного ``HomeostaticCore._tick_counter``.
        Без восстановления автономный режим ``start()``/``stop()`` после рестарта
        начинал бы нумерацию тиков с 1 вместо ``record.tick + 1`` — контур
        «начинался заново», хотя история в БД есть.

        ``tick`` — номер тика последней записи журнала. В историю метод ничего
        не пишет: первая новая medium-запись будет ``tick + 1``.
        """
        with self._lock:
            self._tick = int(tick)
        logger.debug("LayerCoordinator tick restored: %s", self._tick)

    # ------------------------------------------------------------------
    # Циклы потоков
    # ------------------------------------------------------------------
    def _fast_loop(self) -> None:
        """Быстрый поток: держит свежую интероцепцию в ``_fresh_h``."""
        while not self._stop.is_set():
            record = self._state_store.read_full_latest()
            h = record.h if record is not None else StateVector()
            h2, _ = self._fast.tick(h, self._next_tick())
            with self._lock:
                self._fresh_h = h2
            interval_s = self.fast_interval_ms(self._current_mode()) / 1000.0
            self._stop.wait(interval_s)

    def _medium_tick_once(self) -> None:
        """Одна итерация medium-цикла: свежий h → coreg.update → medium.tick.

        Ко-регуляция (separation/proximity/trust/internalization) меняется по
        физическому времени и продвигается здесь, на medium-тике — точно так же,
        как в ручном HomeostaticCore.tick(). Без coreg.update в автономном
        (daemon) режиме диада была бы «заморожена»: separation не росла бы,
        needs_repair не срабатывал бы (нарушение принципа #17).

        Вынесено отдельным методом, чтобы тест мог проверить одну итерацию
        синхронно, без потоков (детерминированно, без flaky).
        """
        with self._lock:
            h = self._fresh_h
        if h is None:
            record = self._state_store.read_full_latest()
            h = record.h if record is not None else StateVector()
        h = self._coreg.update(h, time.time())
        self._medium.tick(h, self._next_tick())

    def _medium_loop(self) -> None:
        """Средний поток: берёт свежий h и запускает полный срединный цикл."""
        while not self._stop.is_set():
            self._medium_tick_once()
            self._stop.wait(self._medium_interval_s)

    def _slow_loop(self) -> None:
        """Медленный поток: режим из журнала + цикл сна."""
        while not self._stop.is_set():
            self._slow.tick(self._current_mode(), self._next_tick())
            self._stop.wait(self._slow_interval_s)

    # ------------------------------------------------------------------
    # Управление потоками
    # ------------------------------------------------------------------
    def start(self) -> None:
        """Создаёт и запускает три daemon-потока."""
        if self._stop.is_set():
            raise RuntimeError("coordinator cannot be restarted after stop()")
        self._threads = []
        for target, name in (
            (self._fast_loop, "hc-fast"),
            (self._medium_loop, "hc-medium"),
            (self._slow_loop, "hc-slow"),
        ):
            thread = threading.Thread(target=target, name=name, daemon=True)
            thread.start()
            self._threads.append(thread)
        logger.info("Layer coordinator started (%s threads)", len(self._threads))

    def stop(self) -> None:
        """Сигналит остановку всем потокам и ждёт их с таймаутом.

        Один общий Event будит все потоки из ``Event.wait(...)`` сразу; затем
        ``join(timeout=1.0)`` ждёт завершения. daemon-потоки не заблокируют
        выход из процесса, но тест сможет проверить, что они реально умерли.
        """
        self._stop.set()
        for thread in self._threads:
            thread.join(timeout=1.0)
        logger.info("Layer coordinator stopped")


__all__ = ["LayerCoordinator"]
