"""
src/homeostatic_core/predictor.py

Conservative action heuristic: HeuristicTransition (phase 0.9a).

HeuristicTransition predicts the immediate effect of one action on the state
vector h_t without learning: it is the deterministic P(h'|h,a) stand-in used
until the trainable Predictor arrives in phase 1 (0.1). It handles all six
active actions (WAIT, QUERY_USER, SELF_PROBE, SAFE_PROBE, CALL_MODEL,
CALL_INTERNET) and raises ValueError for the reserved REFUSE action.

The object is stateless: the genome is passed on every call, so the shield and
the rule controller can share one instance (principle #29). predict() returns a
new StateVector and never mutates its input. It does not clip the result to the
genome bands: an out-of-band prediction is intentional, because the controller
punishes it through the band-error term of the free energy (§8.1). The free
energy F used to scale sleep_pressure accumulation under WAIT is a caller
parameter (default 0.0, the conservative minimum); the rule controller (0.9b)
computes F itself and passes it in, while the heuristic never computes F.

Internalization support (§8.6). The epistemic effect of the four "probing" action
groups is scaled by regulatory support, symmetrically to QUERY_USER: SELF_PROBE and
SAFE_PROBE reduce sigma_self by support(sigma_self); CALL_MODEL and CALL_INTERNET
reduce sigma_world by support(sigma_world); QUERY_USER reduces sigma_user by
support(sigma_user). support falls from initial_support to target_support as the
internalization index I grows, so the effect of an action shrinks with experience:
as an epistemic channel is internalized the agent relies on outside support less.
The caller may pass a per-variable support() callable (the live loop passes
CoregulationManager.regulatory_support, which uses the per-variable I). When it is
omitted (tests / backward compatibility) the heuristic falls back to the inline
formula over the aggregate h.coreg_internalization. sigma_meta has no internalization
variable in the genome, so the SELF_PROBE sigma_meta effect stays fixed.

NOTE: on phase 0.9a this module contains only HeuristicTransition. The trainable
Predictor (P(h'|h,a)) is added in phase 0.1 and will blend with this heuristic.
"""

__version__ = "1.1.0"
__description__ = "Stateless heuristic transition with per-variable internalization support scaling"

import logging
from dataclasses import replace
from typing import TYPE_CHECKING, Callable, Optional

from homeostatic_core.types import Action, StateVector

if TYPE_CHECKING:  # Импорт только для подсказок типов, чтобы не тянуть psycopg.
    from homeostatic_core.genome_registry import GenomeRegistry


# Логгер для модуля
logger = logging.getLogger(__name__)

# Стоимости бюджета на одно действие. В геноме их нет: это константы самой
# эвристики (консервативная оценка «сколько бюджета съедает действие»).
# WAIT почти бесплатен, вызов модели дороже сетевого запроса.
_COST_WAIT = 0.001
_COST_MODEL = 0.05
_COST_INTERNET = 0.02


def _inline_support(
    genome: "GenomeRegistry", variable: str, internalization: float
) -> float:
    """§8.6 support, посчитанный инлайн по агрегатному индексу интернализации.

    ``support = initial_support + (target_support − initial_support)·I``. Это
    резервный путь (fallback), когда predict() не получил пер-переменную функцию
    support, например в юнит-тестах. Живой цикл передаёт
    ``CoregulationManager.regulatory_support`` с ПЕР-переменным ``_I[variable]``;
    здесь же в качестве ``I`` берётся агрегат ``h.coreg_internalization`` (среднее
    трёх индексов), чтобы совпадать с прежним поведением QUERY_USER.
    """
    params = genome.get_internalization(variable)
    initial = float(params["initial_support"])
    target = float(params["target_support"])
    return initial + (target - initial) * float(internalization)


class HeuristicTransition:
    """Консервативный переход P(h'|h,a) без обучения (этап 0.9a).

    Таблица эффектов по шести активным действиям. Каждый вызов возвращает
    НОВЫЙ вектор состояния (исходный не мутируется) и НЕ клипает значения по
    полосам генома: выход за полосу сознательно оставлен «сырым», чтобы
    контроллер (0.9b) через член ошибки полосы (§8.1) сам избегал такого
    действия. REFUSE зарезервирован за щитом и здесь запрещён (ValueError).

    Объект без состояния: геном передаётся в predict() на каждый вызов,
    поэтому щит и контроллер используют один общий экземпляр (принцип #29).
    """

    def predict(
        self,
        h: StateVector,
        action: Action,
        genome: "GenomeRegistry",
        F: float = 0.0,
        support: Optional[Callable[[str], float]] = None,
    ) -> StateVector:
        """Предсказывает состояние после действия ``action``.

        Параметры:
        - ``h`` — текущее состояние h_t;
        - ``action`` — одно из шести активных действий Action;
        - ``genome`` — read-only геном (нужен для kappa_accum/f_saturation и
          параметров интернализации sigma_user/self/world);
        - ``F`` — свободная энергия текущего тика (по умолчанию 0.0). Входит
          ТОЛЬКО в ветку WAIT и масштабирует накопление давления сна через
          ``min(F, f_saturation)``. Эвристика F не вычисляет — это работа
          контроллера (0.9b), который передаст реальное значение.
        - ``support`` — функция ``variable -> support`` (§8.6). Живой цикл
          передаёт ``CoregulationManager.regulatory_support`` (пер-переменный I).
          Если ``None`` — берётся инлайн-формула по агрегату
          ``h.coreg_internalization`` (обратная совместимость и тесты).
        """
        # Копия состояния: predict не имеет права мутировать вход h.
        result = replace(h)

        # Функция поддержки §8.6. Живой цикл передаёт пер-переменный
        # regulatory_support; без неё — инлайн по агрегату интернализации
        # (прежнее поведение QUERY_USER, обратная совместимость и тесты).
        if support is None:
            support = lambda variable: _inline_support(
                genome, variable, h.coreg_internalization
            )

        if action == Action.WAIT:
            # Давление сна растёт от текущей нагрузки F: min(F, f_sat) не даёт
            # единственному тику «переполнить» шкалу при очень большом F.
            endogenous = genome.get_endogenous_params()
            kappa_accum = float(endogenous["kappa_accum"])
            f_sat = float(endogenous["f_saturation"])
            result.sleep_pressure += kappa_accum * (1.0 + min(float(F), f_sat))
            result.budget_margin -= _COST_WAIT
        elif action == Action.QUERY_USER:
            # Вопрос ко-регулятору снижает неопределённость о пользователе.
            # Поддержка (support) падает с ростом интернализации (§8.6):
            # чем автономнее система, тем меньше она «уточняет» у caregiver.
            result.sigma_user -= 0.15 * support("sigma_user")
            # Контакт «лечит» сепарацию: после вопроса caregiver рядом.
            result.coreg_separation = 0.0
        elif action == Action.SELF_PROBE:
            # Проба себя: чуть снижает неопределённость о своих возможностях
            # и о собственной модели. Эффект на sigma_self масштабируется
            # support(sigma_self): с ростом интернализации «спрашивать себя»
            # нужно меньше. sigma_meta переменной интернализации не имеет —
            # его эффект остаётся фиксированным.
            result.sigma_self -= 0.05 * support("sigma_self")
            result.sigma_meta -= 0.03
        elif action == Action.SAFE_PROBE:
            # Безопасная проба действует слабее самопроверки и только на sigma_self;
            # эффект также масштабируется support(sigma_self).
            result.sigma_self -= 0.02 * support("sigma_self")
        elif action == Action.CALL_MODEL:
            # Обращение к модели уточняет модель мира, но стоит бюджета.
            # Эффект масштабируется support(sigma_world) (§8.6).
            result.sigma_world -= 0.10 * support("sigma_world")
            result.budget_margin -= _COST_MODEL
        elif action == Action.CALL_INTERNET:
            # Обращение в сеть уточняет мир чуть сильнее модели и дешевле её;
            # эффект масштабируется support(sigma_world) (§8.6).
            result.sigma_world -= 0.12 * support("sigma_world")
            result.budget_margin -= _COST_INTERNET
        elif action == Action.REFUSE:
            # REFUSE — зарезервированное действие щита, эвристика его не предсказывает.
            raise ValueError(
                "REFUSE is reserved for the viability shield; "
                "the heuristic transition does not predict it"
            )
        else:
            # Защита от тихой ошибки: неизвестное действие не должно «проходить» молча.
            raise ValueError(f"unknown action for heuristic transition: {action!r}")

        return result


__all__ = ["HeuristicTransition"]
