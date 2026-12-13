"""
src/homeostatic_core/layers/medium_layer.py

Medium layer of the loop: full consolidation tick (phase 0.10b).

MediumLayer runs the medium tick (§0.6, every 2000 ms). It receives the current
state from the coordinator (the fast layer has already refreshed interoception in
memory), reads the previous medium record from the append-only store for the
valence history (F_prev, margin_prev), and runs the full cycle:

    controller.tick -> gains.step, mode, action, F_t
    -> valence (§5) -> shield -> sleep_pressure accumulation (§8.8, n_replayed=0)
    -> sleep gate (§8.8: full by sleep_pressure_trigger, micro by
    micro_sleep_pressure_trigger or micro_sleep_interval_ticks +
    micro_sleep_force_delta) -> relief when the gate fires
    -> efferent closure (§8.3): the executed action's epistemic effect (the four
    sigma_* fields) is applied to the real h, floored at its band minima
    -> append a new state version.

The medium tick is the natural place for the sleep gate: it already counts
medium ticks, updates sleep_pressure and knows the current mode, so the
interval is measured in medium ticks (2 s) instead of wall-clock seconds.
A fired sleep cycle relieves sleep_pressure with the same §8.8 formula
(n_replayed > 0); the chosen cycle is recorded in the version metadata
(slept / sleep_mode / sleep_replayed / sleep_twitches / sp before-after),
so sleeps stay auditable through the append-only history alone.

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

The OUTCOME PROVENANCE is recorded explicitly too: metadata.outcome_source is
"heuristic_surrogate" on phase 0 (the heuristic prediction IS the outcome by
construction), metadata.efferent_fields lists the four sigma_* transferred from
the heuristic, and metadata.exogenous_fields lists the non-efferent fields that
changed from sensors/coreg/observe during the tick. On phase 0 the surrogate is
unfit for the yoked admission (phase 1.5), so those triplets go to train only.

The channel divergence |PE_world - PE_user| is a DERIVATIVE logged to
metadata.pe_channel_divergence: it is not a setpoint and not a Tier-0 trigger,
so a legitimate channel asymmetry never forces PROTECTION through chi
(chi_contradictions stays 0.0 until the contradiction_tracker, phase 3).
"""

__version__ = "1.9.0"
__description__ = "Medium layer: consolidation tick, efferent closure, band-entry valence, sleep gating, state append, outcome provenance, PE channel divergence in metadata, source-weighted external PE, restart restore (sleep counters + PE), per-variable support on predicted_next"

import logging
from dataclasses import replace
from typing import TYPE_CHECKING, Mapping, Optional

from homeostatic_core.invariants import band_errors
from homeostatic_core.types import (
    Action,
    CoreAction,
    Mode,
    PredictionError,
    SleepReport,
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


# Поля, которые medium-слой переносит из предсказания эвристики в реальное h
# (§8.3, эфферентная дуга). Список ДОЛЖЕН совпадать с replace() внутри tick()
# и попадает в metadata.efferent_fields — маркер суррогатного исхода для Фазы 1.5.
_EFFERENT_FIELDS: tuple[str, ...] = (
    "sigma_self",
    "sigma_user",
    "sigma_world",
    "sigma_meta",
)


class MediumLayer:
    """Средний слой: полный цикл консолидации на тике 2 с (§0.6).

    Здесь сходятся все производные величины: свободная энергия F_t, шаг
    усилений g_t, валентность, режим, выбор действия, накопление давления сна
    и gating цикла сна по триггерам §8.8 (medium-тик сам решает, пора ли спать).
    Слой читает из ``state_store`` предыдущую срединную запись (для истории
    валентности) и дописывает новую версию состояния.

    ``controller`` — RuleController: ``tick(h)`` возвращает
    ``(действие, g_t, режим, F_t)`` и уже делает шаг усилений.
    ``valence`` — ValenceComputer: тег валентности по изменению F и margin.
    ``shield`` — ViabilityShield: жёсткий гейт перед «исполнением» действия.
    ``endogenous`` — EndogenousActivity: формула sleep_pressure и предикаты
    триггеров сна (§8.8).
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
        ``_ticks_since_last_sleep``/``_sp_at_last_sleep`` — состояние gating
        сна (§8.8): medium-тик сам решает, пора ли спать, а не slow-поток.
        """
        self._controller = controller
        self._valence = valence
        self._shield = shield
        self._endogenous = endogenous
        self._state_store = state_store
        self._genome = genome

        self._pe: PredictionError = PredictionError()
        self._last_h: Optional[StateVector] = None
        # Состояние gating сна (§8.8). Счётчик ведётся в medium-тиках:
        # `_ticks_since_last_sleep` — сколько medium-тиков прошло с последнего
        # сна, `_sp_at_last_sleep` — давление сна сразу после прошлого сна.
        # Эта пара позволяет измерить интервал (micro_sleep_interval_ticks)
        # и накопление за интервал (micro_sleep_force_delta).
        self._ticks_since_last_sleep: int = 0
        self._sp_at_last_sleep: float = 0.0

    # ------------------------------------------------------------------
    # Восстановление состояния (рестарт: продолжение контура, §0.5)
    # ------------------------------------------------------------------
    def restore_sleep_counters(
        self, ticks_since_last_sleep: int, sp_at_last_sleep: float
    ) -> None:
        """Восстанавливает sleep-счётчики gating (§8.8) после рестарта.

        ``ticks_since_last_sleep`` — сколько medium-тиков прошло с последнего
        сна, ``sp_at_last_sleep`` — давление сна сразу после него. Оба берутся
        из последней записи с ``metadata.slept=True``. Без них интервальный
        micro-sleep-триггер и дельта накопления ``sp`` обнулялись бы на каждом
        рестарте (нарушение монотонности для sleep_pressure, §0.5).
        """
        self._ticks_since_last_sleep = int(ticks_since_last_sleep)
        self._sp_at_last_sleep = float(sp_at_last_sleep)
        logger.debug(
            "Medium sleep counters restored: ticks_since_last_sleep=%s "
            "sp_at_last_sleep=%.4f",
            self._ticks_since_last_sleep,
            self._sp_at_last_sleep,
        )

    def restore_pe(self, pe: PredictionError) -> None:
        """Восстанавливает раздельные PE-каналы из последней записи (§0.5, §0.8).

        ``pe`` — ``pe_user``/``pe_world`` последней версии состояния. Без этого
        следующая medium-запись унесла бы ``(0, 0)``, и каналы предсказательной
        ошибки «обнулялись» бы на каждом рестарте, хотя они персистентны в V001.
        В историю метод ничего не пишет: это продолжение уже записанного PE, а не
        новое событие.
        """
        self._pe = pe
        logger.debug(
            "Medium PE restored: pe_user=%.4f pe_world=%.4f",
            pe.pe_user,
            pe.pe_world,
        )

    def _coreg_internalization_detail(self) -> Optional[dict[str, float]]:
        """Пер-переменная интернализация ко-регуляции для metadata (§0.5).

        Берём у контроллера общий CoregulationManager (public property
        ``coreg``). У моков/заглушек (например, ``_MockController`` в тестах
        слоёв) свойства нет — возвращаем None, чтобы metadata просто не
        содержала поле. Благодаря этому ``_I`` восстанавливается при рестарте
        без отдельной персистенции производного артефакта.
        """
        coreg = getattr(self._controller, "coreg", None)
        if coreg is None or not hasattr(coreg, "internalization_detail"):
            return None
        return coreg.internalization_detail()

    def _unresolved_detail(self) -> Optional[dict[str, object]]:
        """Диагностика хронического привода (§6) для metadata.

        Берём у контроллера ModeSystem (public property ``modes``). У моков
        свойства нет — возвращаем None, metadata просто не содержит поле.
        """
        modes = getattr(self._controller, "modes", None)
        if modes is None or not hasattr(modes, "unresolved_details"):
            return None
        return modes.unresolved_details()

    # ------------------------------------------------------------------
    # Внешние ошибки предсказания (§0.8, §8.9)
    # ------------------------------------------------------------------
    def record_prediction_errors(
        self,
        predicted: Mapping[str, float],
        actual_user: Optional[float],
        actual_world: Optional[float],
        world_source: str = "model",
    ) -> PredictionError:
        """Пишет внешние исходы в контроллер и сохраняет раздельные PE.

        Это ОТДЕЛЬНАЯ точка входа: адаптер (0.10c / Фаза 2) вызывает её, когда
        приходит фактический ответ ко-регулятора и фактический результат мира.
        Сам ``tick`` эту функцию не зовёт — без внешнего референта PE остаются
        нулевыми (принцип #22: внутри контура система себя не оценивает).

        ``world_source`` — фактический канал наблюдения мира ("internet"/"model"):
        вес PE_world берётся по нему (§8.9), а не хардкодом "model", чтобы
        ``trust["internet"]`` не был write-only.

        Делегирует расчёт в ``controller.compute_prediction_errors`` (формулы
        §8.9 с весами доверия каналов) и запоминает результат в ``_pe``, чтобы
        следующая запись состояния унесла его в журнал. Возвращает PE.
        """
        # Берём последнее известное состояние (h контроллеру сейчас не нужен,
        # но сигнатура compute_prediction_errors его принимает как reserved).
        h = self._last_h if self._last_h is not None else StateVector()
        self._pe = self._controller.compute_prediction_errors(
            h, predicted, actual_user, actual_world, world_source=world_source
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
        1. прочитать предыдущую запись журнала ради F_prev/margin_prev и prev_h;
        2. ``controller.tick(h)`` — режим, F_t, действие, шаг усилений (§8.1–§8.2);
        3. (валентность отложена до шага 7c — нужен h_next после замыкания);
        4. щит: при блокировке подставляем безопасное действие;
        5. накопление sleep_pressure §8.8 с n_replayed=0;
        6. gating сна §8.8: full — по sleep_pressure_trigger, micro — по
           micro_sleep_pressure_trigger ИЛИ (micro_sleep_interval_ticks +
           micro_sleep_force_delta); при срабатывании — разгрузка sp;
        7. предсказать h_next общего перехода контроллера для исполняемого
           действия (после щита) — то же значение, что участвовало в G(a);
        7b. эфферентное замыкание §8.3: перенести sigma_* исполненного
            действия в реальное h (нижний пол по полосам);
        7c. валентность §5 на h_next: ΔF (f_prev→f_t), ΔM (margin) и бонус
            band_entry (+0.2), если переменная вошла в полосу из-за действия;
        8. записать новую версию состояния (F_t/valence/gains/sp/mode/PE) с
           metadata (action/source/shield_blocked/was_explore/predicted_next +
           поля сна, если он произошёл).
        """
        # 1) Предыдущая запись — для истории валентности (F_prev, margin_prev).
        record = self._state_store.read_full_latest()
        if record is not None:
            f_prev = float(record.F_t)
            margin_prev = float(record.h.viability_margin)
            prev_h: Optional[StateVector] = record.h
        else:
            f_prev = 0.0
            margin_prev = float(h.viability_margin)
            prev_h = None

        # 2) Полный такт контроллера: режим, F_t, действие, шаг усилений.
        action, gains_next, mode, f_t = self._controller.tick(h)

        # 3) Валентность считается ПОЗЖЕ — на шаге 7c, после эфферентного
        #    замыкания: бонус за вход в полосу (§5) требует состояния ПОСЛЕ
        #    действия (h_next), иначе переход sigma_* в полосу не виден.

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

        # 6b) Gating сна (§8.8). Medium-тик сам считает medium-тики с прошлого
        #     сна и решает, пора ли спать. Full — по абсолютному порогу sp,
        #     micro — по форс-порогу ИЛИ по интервалу + накопленной дельте.
        #     Если сон сработал, разгружаем sp той же формулой (n_replayed > 0)
        #     и пишем разгруженное значение в ЭТУ же версию состояния: сон —
        #     событие medium-тика, а не отдельного 600-секундного таймера.
        self._ticks_since_last_sleep += 1
        sp_delta_since_last = sp - self._sp_at_last_sleep
        sleep_report = self._maybe_sleep(sp, mode, sp_delta_since_last)
        sp_after = sp
        if sleep_report is not None:
            sp_after = self._endogenous.update_sleep_pressure(
                sp, f_t, 0.0, int(sleep_report.replayed)
            )
            self._ticks_since_last_sleep = 0
            self._sp_at_last_sleep = sp_after

        # 7) Предсказание следующего состояния для ИСПОЛНЯЕМОГО действия (после
        #    щита) — общий HeuristicTransition контроллера (принцип #29), тот же
        #    вход h и F_t, что в G(a). predicted_next относится к исполняемому
        #    действию, а не к заблокированному щитом.
        #    Пер-переменный support (§8.6) берём у coreg контроллера; у моков
        #    свойства нет — тогда predict сам откатится на агрегат h.
        coreg = getattr(self._controller, "coreg", None)
        support = (
            coreg.regulatory_support
            if coreg is not None and hasattr(coreg, "regulatory_support")
            else None
        )
        h_pred = self._controller.heuristic.predict(
            h, action.action_type, self._genome, F=f_t, support=support
        )

        # 7b) ЭФФЕРЕНТНОЕ ЗАМЫКАНИЕ (§8.3). Раньше эффект действия уходил только
        #     в metadata.predicted_next, а реальное h не менялось — эпистемические
        #     поля группы C (sigma_*) застывали на дефолтах. Это оставляло
        #     эфферентную дугу разомкнутой: контур «вечно исследует», выбирая
        #     действия для снижения неопределённости, но неопределённость не
        #     снижается. Теперь исполненное действие применяется к реальному h.
        #
        #     Переносим ТОЛЬКО четыре sigma_* (это предмет §8.3). Остальные поля
        #     управляются своими модулями и НЕ берутся из эвристики:
        #       - sleep_pressure — endogenous (sp_after, списание сна уже учтено);
        #       - budget_margin — внешний адаптер (Фаза 2); иначе WAIT за ~1000
        #         тиков обнулил бы бюджет и поднял ложный budget_floor;
        #       - coreg_separation — coreg.update (время) + notify_contact
        #         (реальный контакт); «QUERY_USER лечит separation» из эвристики
        #         сломало бы динамику дистресса/починки.
        h_next = replace(
            h,
            sigma_self=h_pred.sigma_self,
            sigma_user=h_pred.sigma_user,
            sigma_world=h_pred.sigma_world,
            sigma_meta=h_pred.sigma_meta,
            sleep_pressure=sp_after,
        )
        # Нижний пол C/E по полосам генома: высокая sigma — легитимный приор
        # «не знаю», её снижают ДЕЙСТВИЯ, а не clamp. Ограничиваем только уход
        # НИЖЕ полосы (неопределённость не может стать отрицательной), чтобы
        # ε-исследование в STABILITY не уводило sigma в минус.
        h_next = self._floor_epistemic(h_next)

        # 7c) Валентность (§5) — ПОСЛЕ эфферентного замыкания, чтобы band_entry
        #     видел переход переменной в полосу, вызванный ИМЕННО исполненным
        #     действием (sigma_* сдвигаются на шаге 7b). ΔF — между f_prev и f_t
        #     (то же F, что пишется в журнал); ΔM — по margin. Нарушение Tier 0
        #     (по текущему h) форсирует v_raw = −1 и гасит бонус.
        violations = self._genome.check_invariants(h)
        valence = self._valence.compute(
            f_prev,
            f_t,
            margin_prev,
            float(h_next.viability_margin),
            bool(violations),
            self._band_entry_occurred(prev_h, h_next),
        )

        # 8) Метаданные записи: действие и его провенанс, предсказание и ПРОВЕНАНС
        #    ИСХОДА. Благодаря им триплет (h_t, action, predicted_next, was_explore)
        #    восстанавливается из журнала версий V001 без training_log (V004):
        #    h_t — это h_vector записи, h_next — h_vector следующей версии.
        #    Поля slept/sleep_* делают цикл сна аудируемым по истории: если
        #    сон сработал в этом тике, в metadata есть режим, число replay,
        #    twitches и давление сна до/после разгрузки. predicted_next — сырое
        #    предсказание эвристики (как участвовало в G(a)).
        #
        #    Провенанс исхода (§8.3, P0): на Фазе 0 h_next — суррогат эвристики,
        #    а не реальный внешний исход, поэтому outcome_source=
        #    "heuristic_surrogate". efferent_fields — что именно перенесено из
        #    предсказания в реальное h; exogenous_fields — какие НЕ-эфферентные
        #    поля изменились за тик от датчиков/coreg/observe (разница входного h
        #    и прошлой записи prev_h). По этим меткам Фаза 1.5 не пускает
        #    суррогатные триплеты в val.
        exogenous_fields = (
            [
                name
                for name in StateVector.field_names()
                if name not in _EFFERENT_FIELDS
                and getattr(h, name) != getattr(prev_h, name)
            ]
            if prev_h is not None
            else []
        )
        metadata = {
            "action": action.action_type.value,
            "source": action.source,
            "shield_blocked": shield_result.blocked,
            "was_explore": action.was_explore,
            "predicted_next": h_pred.to_dict(),
            "outcome_source": "heuristic_surrogate",
            "efferent_fields": list(_EFFERENT_FIELDS),
            "exogenous_fields": exogenous_fields,
            # Рассинхрон каналов предсказательной ошибки — ПРОИЗВОДНАЯ, только в
            # лог (не сетпоинт, не Tier 0): |PE_world − PE_user|. На Фазе 0 это
            # наблюдение за асимметрией (надёжный пользователь / шумный мир), а не
            # вход в chi_contradictions (его пишет contradiction_tracker, Фаза 3).
            "pe_channel_divergence": abs(self._pe.pe_world - self._pe.pe_user),
            # Пер-переменная интернализация ко-регуляции (§0.5): по ней рестарт
            # восстанавливает _I без отдельной персистенции производного
            # артефакта. У моков поле None (см. _coreg_internalization_detail).
            "internalization_detail": self._coreg_internalization_detail(),
            # Хронический привод (§6): сколько тиков и какие переменные непрерывно
            # вне полосы — для аудита и оценки «слепоты» STABILITY.
            "unresolved": self._unresolved_detail(),
            "slept": sleep_report is not None,
        }
        if sleep_report is not None:
            metadata["sleep_mode"] = sleep_report.mode.value
            metadata["sleep_replayed"] = int(sleep_report.replayed)
            metadata["sleep_twitches"] = int(sleep_report.twitches)
            metadata["sleep_pressure_before"] = float(sp)
            metadata["sleep_pressure_after"] = float(sp_after)

        # Записываем версию состояния: реальное h_next с эфферентным эффектом.
        self._state_store.write(
            tick,
            h_next,
            gains_next,
            f_t,
            valence,
            mode,
            self._pe,
            "medium",
            metadata=metadata,
        )

        self._last_h = h_next
        logger.debug(
            "medium tick=%s mode=%s F=%.4f valence=%.3f sp=%.4f->%.4f slept=%s action=%s",
            tick,
            mode.value,
            f_t,
            valence.scalar,
            sp,
            sp_after,
            sleep_report is not None,
            action.action_type.value,
        )
        return action

    def _floor_epistemic(self, h: StateVector) -> StateVector:
        """Поднимает C/E-поля до НИЖНЕЙ границы их полос (нижний пол, не clamp).

        Высокая sigma — легитимный приор «не знаю»: её должна снижать
        эфферентная дуга (действия), а не clamp, поэтому верхнюю границу полосы
        мы НЕ трогаем. Ограничиваем только уход НИЖЕ полосы: неопределённость не
        может стать отрицательной, а ε-исследование в STABILITY (g7≈0.3) не
        должно уводить sigma_self под band-min. Возвращает новый вектор.
        """
        values = h.to_dict()
        for spec in self._genome.get_setpoints():
            # Только эпистемические (C) и проприоцептивные (E) поля имеют
            # осмысленный нижний пол; ресурсы (B) и ко-регуляция (D) — нет.
            if StateVector.group_of(spec.name) not in ("C", "E"):
                continue
            if values[spec.name] < spec.min_val:
                values[spec.name] = spec.min_val
        return StateVector(**values)

    def _band_entry_occurred(
        self, prev_h: Optional[StateVector], curr_h: StateVector
    ) -> bool:
        """True, если хоть одна переменная вошла в полосу на этом тике (§5).

        Сравниваем ρ_i по всем сетпоинтам между прошлой записью (``prev_h``)
        и состоянием ПОСЛЕ исполненного действия (``curr_h`` = ``h_next``):
        поле, у которого ρ было >0, а стало 0, «вошло в полосу». Нет прошлой
        записи (первый тик) — входа нет (False).
        """
        if prev_h is None:
            return False
        setpoints = self._genome.get_setpoints()
        prev_errors = band_errors(prev_h, setpoints)
        curr_errors = band_errors(curr_h, setpoints)
        for name, prev_rho in prev_errors.items():
            if prev_rho > 0.0 and curr_errors.get(name, 0.0) == 0.0:
                return True
        return False

    def _maybe_sleep(
        self,
        sp: float,
        mode: Mode,
        sp_delta_since_last: float,
    ) -> Optional[SleepReport]:
        """Решает, пора ли спать, и выполняет цикл сна (§8.8).

        В PROTECTION вызывается ``micro_sleep_due`` (форс-порог давления ИЛИ
        плановый интервал + накопленная дельта), в остальных режимах —
        ``full_sleep_due`` (абсолютный порог ``sleep_pressure_trigger``).
        Возвращает ``SleepReport`` выполненного цикла или ``None``, если сон
        не нужен. Разгрузку sp делает вызывающий ``tick`` той же формулой
        ``update_sleep_pressure`` с ``n_replayed = report.replayed``.
        """
        if mode == Mode.PROTECTION:
            due = self._endogenous.micro_sleep_due(
                sp, self._ticks_since_last_sleep, sp_delta_since_last
            )
        else:
            due = self._endogenous.full_sleep_due(sp)
        if not due:
            return None
        # Живой g7 (§4.3): n_twitch = floor(twitch_base · g7), а не хардкод 0.1.
        # Берём текущий вектор усилений контроллера (g7 = exploration_gain).
        g7 = self._controller.gains.get_all().exploration_gain
        return self._endogenous.sleep_cycle(mode, exploration_gain=g7)


__all__ = ["MediumLayer"]
