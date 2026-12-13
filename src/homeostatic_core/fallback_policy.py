"""
src/homeostatic_core/fallback_policy.py

Safe-action fallback without a predictor: FallbackPolicy (phase 0.9a).

FallbackPolicy chooses the safe action used when the rule controller cannot
produce a viable candidate (no predictor, all candidates blocked, LLM disabled).
It deliberately depends on nothing but the genome and the current state: it does
NOT import the predictor, the self-model or the controller (principle #11). The
only signal it reads from h is coreg_separation: strong separation asks the
caregiver (QUERY_USER), otherwise the loop waits.

Both the allowed actions and the separation threshold live in tier_1.fallback of
the genome, so the policy shares one source of truth with the co-regulation
repair threshold instead of hard-coding a module constant.
"""

__version__ = "1.0.0"
__description__ = "Predictor-free safe-action fallback driven by the genome"

import logging
from typing import TYPE_CHECKING

from homeostatic_core.types import Action, StateVector

if TYPE_CHECKING:  # Импорт только для подсказок типов, чтобы не тянуть psycopg.
    from homeostatic_core.genome_registry import GenomeRegistry


# Логгер для модуля
logger = logging.getLogger(__name__)


class FallbackPolicy:
    """Безопасное действие без предиктора (принцип #11).

    Читает из ``tier_1.fallback``: ``safe_actions`` (список допустимых действий)
    и ``separation_repair_threshold`` (порог «высокой» сепарации). Ничего
    другого не импортирует — ни predictor, ни self_model, ни controller: иначе
    fallback перестал бы быть последней линией защиты и зависел бы от той самой
    логики, которую призван заменять.
    """

    def __init__(self, genome: "GenomeRegistry") -> None:
        params = genome.get_fallback_params()
        # Преобразуем строки из YAML в Action уже на этапе конструктора: опечатка
        # в геноме должна падать здесь, а не в середине выбора действия.
        self._safe_actions = [Action(name) for name in params["safe_actions"]]
        self._separation_threshold = float(params["separation_repair_threshold"])

    def choose(self, h: StateVector) -> Action:
        """Возвращает безопасное действие для состояния ``h``.

        Логика:
        - если ``h.coreg_separation`` выше порога из генома и QUERY_USER
          разрешён в safe_actions — вернуть QUERY_USER (зовём ко-регулятора);
        - иначе WAIT, если он разрешён;
        - иначе первое действие из safe_actions (страховка на случай, если
          геном урезал набор до одного действия).
        """
        if (
            h.coreg_separation > self._separation_threshold
            and Action.QUERY_USER in self._safe_actions
        ):
            return Action.QUERY_USER
        if Action.WAIT in self._safe_actions:
            return Action.WAIT
        return self._safe_actions[0]


__all__ = ["FallbackPolicy"]
