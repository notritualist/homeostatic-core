"""
src/homeostatic_core/layers/slow_layer.py

Slow layer of the loop: sleep cycle and sleep_pressure relief (phase 0.10b).

SlowLayer runs the slow tick (§0.6, every 600 000 ms or on a trigger). It reads
the latest state version, runs one endogenous sleep cycle in the given mode
(micro-sleep in PROTECTION, full sleep otherwise), relieves sleep_pressure with
the ACTUAL number of replayed episodes (n_replayed = report.replayed > 0), fills
the SleepReport sleep_pressure_before/after fields and appends the updated state.

This is the relief point of the single §8.8 sleep_pressure formula; the medium
layer is the accumulation point (n_replayed = 0). Passing n_replayed = 0 here by
mistake would leave the accumulation unopposed and drive sleep_pressure to 1.0
(the "depressive attractor" of §10).
"""

__version__ = "1.0.0"
__description__ = "Slow layer: sleep cycle and sleep_pressure relief"

import logging
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from homeostatic_core.types import (
    GainVector,
    Mode,
    PredictionError,
    StateVector,
    Valence,
    ValenceLabel,
)

if TYPE_CHECKING:  # Импорт только для подсказок типов, чтобы не тянуть psycopg.
    from homeostatic_core.endogenous import EndogenousActivity
    from homeostatic_core.genome_registry import GenomeRegistry
    from homeostatic_core.state_store import StateStore


# Логгер для модуля
logger = logging.getLogger(__name__)


class SlowLayer:
    """Медленный слой: цикл сна и разгрузка давления сна (§0.6, §8.8).

    На медленном тике слой запускает эндогенную активность (micro-sleep в
    PROTECTION, full sleep в остальных режимах) и разгружает sleep_pressure на
    число реально воспроизведённых эпизодов. Режим приходит параметром от
    координатора (медленный слой не зовёт medium напрямую).

    ``endogenous`` — EndogenousActivity: ``sleep_cycle(mode)`` и единая формула
    ``update_sleep_pressure(...)``.
    ``genome`` — read-only геном (зарезервирован; параметры сна берёт endogenous).
    ``state_store`` — append-only журнал: читаем последнюю версию и дописываем.
    """

    def __init__(
        self,
        endogenous: "EndogenousActivity",
        genome: "GenomeRegistry",
        state_store: "StateStore",
    ) -> None:
        """Сохраняет зависимости медленного слоя."""
        self._endogenous = endogenous
        self._genome = genome
        self._state_store = state_store

    def tick(self, mode: Mode, tick: int = 0) -> Any:
        """Один медленный тик: сон → разгрузка sleep_pressure → запись.

        Порядок:
        1. прочитать последнюю версию состояния (h, F_t и «прочие» поля);
        2. ``endogenous.sleep_cycle(mode)`` — micro/full sleep, отчёт;
        3. ``update_sleep_pressure(sp, F_t, S, n_replayed=report.replayed)`` —
           РАЗГРУЗКА (n_replayed>0), а не накопление;
        4. заполнить sleep_pressure_before/after в отчёте;
        5. дописать новую версию состояния с обновлённым sleep_pressure.

        Возвращает SleepReport (тип не аннотирован строкой, чтобы не тянуть
        импорт типа в рантайме; на деле это ``homeostatic_core.types.SleepReport``).
        """
        # 1) Последняя версия — источник h, F_t и полей, которые не меняем.
        record = self._state_store.read_full_latest()
        if record is not None:
            h = record.h
            f_t = float(record.F_t)
            gains = record.g
            valence = record.valence
            pe = record.pe
        else:
            h = StateVector()
            f_t = 0.0
            gains = GainVector()
            valence = Valence(0.0, ValenceLabel.NEUTRAL)
            pe = PredictionError()

        sp_before = float(h.sleep_pressure)

        # 2) Цикл сна для текущего режима (micro в PROTECTION, full иначе).
        report = self._endogenous.sleep_cycle(mode)

        # 3) РАЗГРУЗКА давления сна: n_replayed = число воспроизведённых эпизодов.
        #    S_t = 0.0 — на медленном тике новой неожиданности нет; разгрузка
        #    kappa_relief·n_replayed доминирует над малым накоплением.
        sp_after = self._endogenous.update_sleep_pressure(
            sp_before, f_t, 0.0, int(report.replayed)
        )

        # 4) Заполняем поля давления сна в отчёте (before/after цикла).
        report = replace(
            report,
            sleep_pressure_before=sp_before,
            sleep_pressure_after=sp_after,
        )

        # 5) Дописываем состояние с обновлённым sleep_pressure.
        h2 = replace(h, sleep_pressure=sp_after)
        self._state_store.write(
            tick, h2, gains, f_t, valence, mode, pe, "slow"
        )

        logger.debug(
            "slow tick=%s mode=%s replayed=%s sp %.4f->%.4f",
            tick,
            mode.value,
            report.replayed,
            sp_before,
            sp_after,
        )
        return report


__all__ = ["SlowLayer"]
