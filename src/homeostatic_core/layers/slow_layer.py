"""
src/homeostatic_core/layers/slow_layer.py

Slow layer of the loop: reserved for slow maintenance tasks (phase 0.10b).

The sleep gate and sleep cycles moved to the medium layer in this revision:
the medium tick already counts medium ticks, updates sleep_pressure and knows
the current mode, so full sleep is triggered by sleep_pressure_trigger and
micro-sleep by micro_sleep_pressure_trigger or (micro_sleep_interval_ticks +
micro_sleep_force_delta) exactly where those values are computed. The slow
layer therefore no longer runs sleep cycles by a wall-clock timer; it stays in
the loop as the future home of genuinely slow work (model refreshes, artifact
versioning, phase 1+ model updates) and returns an empty SleepReport until such
tasks exist.
"""

__version__ = "2.0.0"
__description__ = "Slow layer: reserved for slow maintenance tasks"


import logging
from typing import TYPE_CHECKING

from homeostatic_core.types import Mode, SleepReport

if TYPE_CHECKING:  # Импорт только для подсказок типов, чтобы не тянуть psycopg.
    from homeostatic_core.endogenous import EndogenousActivity
    from homeostatic_core.genome_registry import GenomeRegistry
    from homeostatic_core.state_store import StateStore


# Логгер для модуля
logger = logging.getLogger(__name__)


class SlowLayer:
    """Медленный слой: зарезервирован под медленные задачи (§0.6, §8.8).

    Раньше слой безусловно запускал цикл сна каждые 600 с, из-за чего сон
    срабатывал независимо от давления сна. Сейчас gating и сам сон живут в
    medium-слое (там считаются medium-тики и sleep_pressure). Здесь остаются
    зависимости на будущее (обновление моделей/артефактов Фазы 1+), но на
    0.10b медленный тик ничего не меняет и не пишет в журнал.

    ``endogenous``/``genome``/``state_store`` сохранены в конструкторе как
    зарезервированные зависимости: публичный API слоя не меняется, когда
    появятся реальные медленные задачи.
    """

    def __init__(
        self,
        endogenous: "EndogenousActivity",
        genome: "GenomeRegistry",
        state_store: "StateStore",
    ) -> None:
        """Сохраняет зарезервированные зависимости медленного слоя."""
        self._endogenous = endogenous
        self._genome = genome
        self._state_store = state_store

    def tick(self, mode: Mode, tick: int = 0) -> SleepReport:
        """Один медленный тик: сон больше не исполняется здесь.

        Возвращает пустой отчёт с текущим режимом. Сон (полный или micro)
        запускается medium-слоем по триггерам §8.8; ручной
        ``HomeostaticCore.sleep_cycle()`` выполняет принудительный цикл с
        разгрузкой и записью отдельно.
        """
        report = SleepReport(mode=mode)
        logger.debug(
            "slow tick=%s mode=%s: no slow task scheduled", tick, mode.value
        )
        return report


__all__ = ["SlowLayer"]

