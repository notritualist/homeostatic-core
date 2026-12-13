"""
src/homeostatic_core/layers/fast_layer.py

Fast layer of the loop: real substrate interoception on the fast tick (phase 0.10b).

FastLayer is the fastest of the three layers (§0.6). On every fast tick it reads
the real sensors through the InteroceptionManager, overwrites ONLY the group A
fields (intero_*) and viability_margin in h_t, and then runs the hard viability
shield. It never touches the medium fields (F_t, valence, gains, sleep_pressure,
mode, actions): those belong to the medium tick.

The layer deliberately does NOT persist anything to the state store. Writing a
full record every 200 ms would flood the append-only history (hundreds of
thousands of rows per day) and ruin the replay window (§5): the sleep replay
would only see the last few minutes of fast polling instead of meaningful medium
events. Instead the fresh interoception reaches the medium layer through the
coordinator in memory, and only the medium tick appends a state version.
"""

__version__ = "1.0.0"
__description__ = "Fast layer: substrate interoception and viability shield only"

import logging
from typing import TYPE_CHECKING, Optional

from homeostatic_core.types import Action, GainVector, ShieldResult, StateVector

if TYPE_CHECKING:  # Импорт только для подсказок типов, чтобы не тянуть psycopg/датчики.
    from homeostatic_core.gains import GainSystem
    from homeostatic_core.genome_registry import GenomeRegistry
    from homeostatic_core.interoception.manager import InteroceptionManager
    from homeostatic_core.viability_shield import ViabilityShield


# Логгер для модуля
logger = logging.getLogger(__name__)


class FastLayer:
    """Быстрый слой: чтение интероцепции и жёсткий щит (§0.6).

    Задача слоя — на каждом быстром тике (200 мс / множитель режима) получить
    свежие показания датчиков тела и проверить их щитом жизнеспособности.
    Слой НЕ хранит состояние контура и НЕ пишет в журнал версий: его результат
    (свежий h_t) — это транзитный вход medium-тика, который передаёт координатор.

    ``interoception`` — менеджер датчиков (InteroceptionManager); его метод
    ``apply(h, tick)`` перезаписывает intero_* и viability_margin.
    ``shield`` — жёсткий щит (ViabilityShield), проверяет инварианты Tier 0.
    ``genome`` — read-only геном; хранится как зарезервированный (инварианты
    проверяет щит, у него уже есть геном).
    ``gains`` — общий GainSystem (третий класс §2): быстрый слой лишь читает
    текущий g_t, чтобы передать его в щит; шаг усилений делает medium-слой.
    """

    def __init__(
        self,
        interoception: "InteroceptionManager",
        shield: "ViabilityShield",
        genome: "GenomeRegistry",
        gains: "GainSystem",
    ) -> None:
        """Сохраняет зависимости быстрого слоя.

        Ничего не читает из датчиков и не трогает геном на этапе создания:
        это чистые ссылки, нужные на каждом тике.
        """
        self._interoception = interoception
        self._shield = shield
        self._genome = genome
        self._gains = gains

    def tick(
        self,
        h: StateVector,
        tick: int = 0,
        phase: Optional[int] = None,
    ) -> tuple[StateVector, ShieldResult]:
        """Один быстрый тик: интероцепция + проверка щитом.

        Порядок:
        1. ``interoception.apply(h, tick)`` перезаписывает ТОЛЬКО intero_* и
           viability_margin и возвращает новый вектор (исходный не мутируется).
        2. Берём текущий вектор усилений g_t из общего GainSystem — он нужен
           щиту для шага «высокая защитная нагрузка». Сам слой шаг усилений
           НЕ делает (это medium-тик).
        3. ``shield.check(h2, Action.WAIT, g)``: на быстром тике действие ещё
           не выбрано, поэтому передаём безопасный WAIT. Шаг 1 щита (инварианты
           Tier 0) всё равно выполняется первым и возвращает список нарушений —
           именно их и пишет/сообщает быстрый слой.

        Возвращает новый вектор состояния и результат щита.
        """
        # 1) Интероцепция: overwrite полей группы A + viability_margin.
        h2 = self._interoception.apply(h, tick)

        # 2) Текущие усиления для щита. Если GainSystem не передан (редкий
        #    тестовый случай), берём дефолтный вектор — щит всё равно работает.
        gains_now = (
            self._gains.get_all() if self._gains is not None else GainVector()
        )

        # 3) Щит. WAIT никогда не блокируется бюджетом/threat/REFUSE, поэтому
        #    результат несёт именно нарушения инвариантов Tier 0 (если они есть).
        result = self._shield.check(h2, Action.WAIT, gains_now, phase=phase)

        logger.debug(
            "fast tick=%s blocked=%s violations=%s",
            tick,
            result.blocked,
            len(result.violations),
        )
        return h2, result


__all__ = ["FastLayer"]
