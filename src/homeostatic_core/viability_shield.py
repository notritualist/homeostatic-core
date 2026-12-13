"""
src/homeostatic_core/viability_shield.py

Hard viability gate of the loop: ViabilityShield (phase 0.9a).

The shield is the last line of defence before an action is executed. It never
scores actions and never optimises: it only blocks. check(h, action, gains, phase)
returns a ShieldResult and applies four checks in a fixed order:

1. any Tier 0 invariant violation -> block, report the violations, fallback WAIT;
2. budget below the panic threshold -> block the expensive CALL_MODEL / CALL_INTERNET;
3. threat above 0.5 -> block everything except WAIT / QUERY_USER / SAFE_PROBE;
4. REFUSE before phase 3 -> block, fallback WAIT.

The order matters: Tier 0 is always evaluated first so its violations are
reported even when another rule would also fire. The shield shares one
HeuristicTransition with the rule controller (principle #29) and receives the
current phase on every call (the controller knows the global phase, the shield
does not). The interoception manager is optional: on phase 0.9a check() works
from h and gains, where the fast layer has already written the interoception
fields and the viability margin; phase 0.10b passes the real manager.
"""

__version__ = "1.0.0"
__description__ = "Hard viability gate with fixed check order and REFUSE block"

import logging
from typing import TYPE_CHECKING, Optional

from homeostatic_core.types import Action, GainVector, ShieldResult, StateVector

if TYPE_CHECKING:  # Импорт только для подсказок типов, чтобы не тянуть psycopg/датчики.
    from homeostatic_core.genome_registry import GenomeRegistry
    from homeostatic_core.interoception.manager import InteroceptionManager
    from homeostatic_core.predictor import HeuristicTransition


# Логгер для модуля
logger = logging.getLogger(__name__)

# Защитная нагрузка выше этого значения сужает набор действий до безопасных (§4.3).
_THREAT_BLOCK_THRESHOLD = 0.5
# REFUSE разрешён только начиная с Фазы 3 (принцип #27: слот, не фича).
_REFUSE_PHASE = 3
# Действия, которые остаются доступными при высокой защитной нагрузке.
_SAFE_UNDER_THREAT = frozenset({Action.WAIT, Action.QUERY_USER, Action.SAFE_PROBE})
# Дорогие действия, которые блокируются при истощении бюджета.
_EXPENSIVE_ACTIONS = frozenset({Action.CALL_MODEL, Action.CALL_INTERNET})


class ViabilityShield:
    """Жёсткий гейт жизнеспособности (принципы #18, #27, #29).

    ``genome`` — read-only реестр (инварианты Tier 0, fallback-пороги).
    ``interoception`` — менеджер датчиков (опционально; на 0.9a не нужен,
    проверки идут по ``h`` и ``gains``, куда fast-слой уже записал intero_* и
    viability_margin). Можно передать ``None``; 0.10b передаст реальный.
    ``heuristic`` — общий с контроллером HeuristicTransition (принцип #29):
    ОБЯЗАТЕЛЕН, щит не создаёт свой экземпляр. Общий объект нужен, чтобы щит и
    контроллер не разошлись в предсказаниях.
    ``phase`` — текущая фаза системы (дефолт 0). Может быть переопределена
    параметром ``phase`` в check(), потому что реальную фазу знает контроллер.
    """

    def __init__(
        self,
        genome: "GenomeRegistry",
        interoception: Optional["InteroceptionManager"] = None,
        heuristic: Optional["HeuristicTransition"] = None,
        phase: int = 0,
    ) -> None:
        # heuristic обязателен: два разных экземпляра разойдутся в предсказаниях.
        if heuristic is None:
            raise ValueError(
                "heuristic is required: the shield and the rule controller "
                "must share one HeuristicTransition (principle #29)"
            )
        self._genome = genome
        self._interoception = interoception
        self._heuristic = heuristic
        self._phase = int(phase)

        # Порог паники бюджета берём из Tier 1 генома.
        fallback = genome.get_fallback_params()
        self._budget_panic = float(fallback["budget_panic_threshold"])

    @property
    def heuristic(self) -> "HeuristicTransition":
        """Общий HeuristicTransition (принцип #29) — только чтение."""
        return self._heuristic

    @property
    def phase(self) -> int:
        """Фаза по умолчанию (может быть переопределена параметром check())."""
        return self._phase

    def check(
        self,
        h: StateVector,
        action: Action,
        gains: GainVector,
        phase: Optional[int] = None,
    ) -> ShieldResult:
        """Проверяет действие по фиксированному порядку из четырёх шагов.

        Порядок обязателен (критерии #8 и #17):
        1) Tier 0 — ВСЕГДА первым, чтобы нарушения попали в ``violations``;
        2) бюджет — блок дорогих действий при budget_margin < panic;
        3) threat — блок всех, кроме WAIT/QUERY_USER/SAFE_PROBE;
        4) REFUSE — запрещён до Фазы 3.

        ``phase=None`` означает «взять self._phase» (дефолт 0). Контроллер
        (0.9b) передаёт реальную фазу системы явно.
        """
        effective_phase = self._phase if phase is None else int(phase)

        # Шаг 1: инварианты Tier 0 проверяются всегда и первыми.
        violations = self._genome.check_invariants(h)
        if violations:
            logger.debug(
                "Shield blocks action %s: Tier 0 violations %s", action, violations
            )
            return ShieldResult(
                blocked=True, violations=violations, fallback_action=Action.WAIT
            )

        # Шаг 2: истощение бюджета — режем только дорогие действия.
        if h.budget_margin < self._budget_panic and action in _EXPENSIVE_ACTIONS:
            logger.debug(
                "Shield blocks expensive action %s: budget %.3f < panic %.3f",
                action,
                h.budget_margin,
                self._budget_panic,
            )
            return ShieldResult(
                blocked=True, violations=[], fallback_action=Action.WAIT
            )

        # Шаг 3: высокая защитная нагрузка — сужаем набор до безопасных.
        if (
            gains.threat_gain > _THREAT_BLOCK_THRESHOLD
            and action not in _SAFE_UNDER_THREAT
        ):
            logger.debug(
                "Shield blocks action %s under threat %.3f",
                action,
                gains.threat_gain,
            )
            return ShieldResult(
                blocked=True, violations=[], fallback_action=Action.WAIT
            )

        # Шаг 4: REFUSE разрешён только с Фазы 3.
        if action == Action.REFUSE and effective_phase < _REFUSE_PHASE:
            logger.debug(
                "Shield blocks REFUSE before phase %s (current %s)",
                _REFUSE_PHASE,
                effective_phase,
            )
            return ShieldResult(
                blocked=True, violations=[], fallback_action=Action.WAIT
            )

        # Все проверки пройдены — действие разрешено.
        return ShieldResult(blocked=False, violations=[], fallback_action=None)


__all__ = ["ViabilityShield"]
