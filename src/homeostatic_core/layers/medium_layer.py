"""
src/homeostatic_core/layers/medium_layer.py

Medium layer of the loop: full consolidation tick (phase 0.10b).

MediumLayer runs the medium tick (§0.6, every 2000 ms). It receives the current
state from the coordinator (the fast layer has already refreshed interoception in
memory), reads the previous medium record from the append-only store for the
valence history (F_prev, margin_prev), and runs the full cycle:

    controller.tick -> gains.step, mode, action, F_t
    -> valence (§5) -> shield -> sleep_pressure accumulation (§8.8, n_replayed=0)
    -> append a new state version.

It writes F_t, valence, gains, mode and sleep_pressure to the state store exactly
per §0.6, and returns the chosen action. The chosen action and its provenance —
action name, source, the shield block flag, was_explore and the heuristic
predicted_next — are recorded in the state version metadata (V001), so the
training triplet (h_t, action, predicted_next; h_next comes from the next state
version) stays reconstructable from the history alone. The full training_log row
(V004) still waits for phase 1. The separate prediction-error channels
PE_user / PE_world are computed only from external outcomes (principle #22) via a
dedicated record_prediction_errors entry point; on phase 0.10b they default to
(0.0, 0.0), never None.
"""

__version__ = "1.0.0"
__description__ = "Medium layer: full consolidation tick and state append"

import logging
from dataclasses import replace
from typing import TYPE_CHECKING, Mapping, Optional

from homeostatic_core.types import (
    Action,
    CoreAction,
    PredictionError,
    StateVector,
)

if TYPE_CHECKING:  # Импорт только для подсказок типов, чтобы не тянуть psycopg.
    from homeostatic_core.controller import RuleController
    from homeostatic_core.endogenous import EndogenousActivity
    from homeostatic_core.genome_registry import GenomeRegistry
    from homeostatic_core.state_store import StateStore
    from homeostatic_core.valence import ValenceComputer
    from homeostatic_core.viability_shield import ViabilityShield


# Логгер для модуля
logger = logging.getLogger(__name__)


class MediumLayer:
    """Средний слой: полный цикл консолидации на тике 2 с (§0.6).

    Здесь сходятся все производные величины: свободная энергия F_t, шаг
    усилений g_t, валентность, режим, выбор действия и накопление давления сна.
    Слой читает из ``state_store`` предыдущую срединную запись (для истории
    валентности) и дописывает новую версию состояния.

    ``controller`` — RuleController: ``tick(h)`` возвращает
    ``(действие, g_t, режим, F_t)`` и уже делает шаг усилений.
    ``valence`` — ValenceComputer: тег валентности по изменению F и margin.
    ``shield`` — ViabilityShield: жёсткий гейт перед «исполнением» действия.
    ``endogenous`` — EndogenousActivity: единая формула sleep_pressure (§8.8).
    ``state_store`` — append-only журнал версий (read + write).
    ``genome`` — read-only геном (проверка инвариантов для override валентности).
    """

    def __init__(
        self,
        controller: "RuleController",
        valence: "ValenceComputer",
        shield: "ViabilityShield",
        endogenous: "EndogenousActivity",
        state_store: "StateStore",
        genome: "GenomeRegistry",
    ) -> None:
        """Сохраняет зависимости среднего слоя.

        ``_pe`` — последние раздельные ошибки предсказания. По умолчанию
        (0.0, 0.0): на 0.10b внешнего референта ещё нет, поэтому ``write``
        всегда получает валидный объект ``PredictionError``, а не ``None``.
        ``_last_h`` — последний записанный вектор; нужен, чтобы
        ``record_prediction_errors`` мог передать его контроллеру.
        """
        self._controller = controller
        self._valence = valence
        self._shield = shield
        self._endogenous = endogenous
        self._state_store = state_store
        self._genome = genome

        self._pe: PredictionError = PredictionError()
        self._last_h: Optional[StateVector] = None

    # ------------------------------------------------------------------
    # Внешние ошибки предсказания (§0.8, §8.9)
    # ------------------------------------------------------------------
    def record_prediction_errors(
        self,
        predicted: Mapping[str, float],
        actual_user: Optional[float],
        actual_world: Optional[float],
    ) -> PredictionError:
        """Пишет внешние исходы в контроллер и сохраняет раздельные PE.

        Это ОТДЕЛЬНАЯ точка входа: адаптер (0.10c / Фаза 2) вызывает её, когда
        приходит фактический ответ ко-регулятора и фактический результат мира.
        Сам ``tick`` эту функцию не зовёт — без внешнего референта PE остаются
        нулевыми (принцип #22: внутри контура система себя не оценивает).

        Делегирует расчёт в ``controller.compute_prediction_errors`` (формулы
        §8.9 с весами доверия каналов) и запоминает результат в ``_pe``, чтобы
        следующая запись состояния унесла его в журнал. Возвращает PE.
        """
        # Берём последнее известное состояние (h контроллеру сейчас не нужен,
        # но сигнатура compute_prediction_errors его принимает как reserved).
        h = self._last_h if self._last_h is not None else StateVector()
        self._pe = self._controller.compute_prediction_errors(
            h, predicted, actual_user, actual_world
        )
        return self._pe

    # ------------------------------------------------------------------
    # Один срединный тик
    # ------------------------------------------------------------------
    def tick(
        self,
        h: StateVector,
        tick: int = 0,
        phase: Optional[int] = None,
    ) -> CoreAction:
        """Полный срединный цикл: F → gains → valence → mode → shield → write.

        ``h`` — текущее состояние с уже обновлённой интероцепцией (его передаёт
        координатор после fast-тика). Поля h.sleep_pressure/budget_margin/... уже
        отражают предыдущую среднюю запись, поэтому слой продолжает с них.

        Порядок:
        1. прочитать предыдущую запись журнала ради F_prev и margin_prev;
        2. ``controller.tick(h)`` — режим, F_t, действие, шаг усилений (§8.1–§8.2);
        3. валентность §5 (override −1 при нарушении Tier 0);
        4. щит: при блокировке подставляем безопасное действие;
        5. накопление sleep_pressure §8.8 с n_replayed=0;
        6. предсказать h_next общего перехода контроллера для исполняемого
           действия (после щита) — то же значение, что участвовало в G(a);
        7. записать новую версию состояния (F_t/valence/gains/sp/mode/PE) с
           metadata (action/source/shield_blocked/was_explore/predicted_next).
        """
        # 1) Предыдущая запись — для истории валентности (F_prev, margin_prev).
        record = self._state_store.read_full_latest()
        if record is not None:
            f_prev = float(record.F_t)
            margin_prev = float(record.h.viability_margin)
        else:
            f_prev = 0.0
            margin_prev = float(h.viability_margin)

        # 2) Полный такт контроллера: режим, F_t, действие, шаг усилений.
        action, gains_next, mode, f_t = self._controller.tick(h)

        # 3) Валентность. Нарушение Tier 0 (отдельная проверка) форсирует −1.
        violations = self._genome.check_invariants(h)
        valence = self._valence.compute(
            f_prev,
            f_t,
            margin_prev,
            float(h.viability_margin),
            bool(violations),
            False,  # band_entry: вход в полосу отдельно здесь не моделируем
        )

        # 4) Жёсткий щит. Контроллер никогда не предлагает REFUSE, но щит может
        #    заблокировать действие по бюджету/угрозе — тогда берём его fallback.
        shield_result = self._shield.check(
            h, action.action_type, gains_next, phase=phase
        )
        if shield_result.blocked:
            fallback = shield_result.fallback_action or Action.WAIT
            logger.debug(
                "medium: shield blocked %s -> %s (%s)",
                action.action_type.value,
                fallback.value,
                shield_result.violations,
            )
            action = CoreAction(
                action_type=fallback,
                parameters={},
                confidence=0.0,
                reasoning=(
                    f"shield blocked {action.action_type.value}: "
                    f"{shield_result.violations}"
                ),
                source="shield",
            )

        # 5) Накопление давления сна (§8.8): n_replayed=0 на срединном тике.
        #    S_t = |F_t − F_prev| — неожиданность относительно прошлого такта.
        surprise = abs(f_t - f_prev)
        sp = self._endogenous.update_sleep_pressure(
            float(h.sleep_pressure), f_t, surprise, 0
        )
        # 6) Обновляем sleep_pressure В h ДО записи (иначе в журнал уйдёт старое).
        h2 = replace(h, sleep_pressure=sp)

        # 7) Предсказание следующего состояния для ИСПОЛНЯЕМОГО действия (после
        #    щита). Используем общий эвристический переход контроллера (принцип
        #    #29) и тот же вход h и F_t, что были при выборе действия. Так
        #    predicted_next относится именно к исполняемому действию, а не к
        #    заблокированному щитом, и совпадает с h_next из расчёта G(a).
        h_pred = self._controller.heuristic.predict(
            h, action.action_type, self._genome, F=f_t
        )

        # 8) Метаданные записи: действие и его провенанс плюс предсказание.
        #    Благодаря им триплет (h_t, action, predicted_next, was_explore)
        #    восстанавливается из журнала версий V001 без training_log (V004):
        #    h_t — это h_vector записи, h_next — h_vector следующей версии.
        metadata = {
            "action": action.action_type.value,
            "source": action.source,
            "shield_blocked": shield_result.blocked,
            "was_explore": action.was_explore,
            "predicted_next": h_pred.to_dict(),
        }

        # Записываем версию состояния. pe всегда объект (не None).
        self._state_store.write(
            tick,
            h2,
            gains_next,
            f_t,
            valence,
            mode,
            self._pe,
            "medium",
            metadata=metadata,
        )

        self._last_h = h2
        logger.debug(
            "medium tick=%s mode=%s F=%.4f valence=%.3f sp=%.4f action=%s",
            tick,
            mode.value,
            f_t,
            valence.scalar,
            sp,
            action.action_type.value,
        )
        return action


__all__ = ["MediumLayer"]
