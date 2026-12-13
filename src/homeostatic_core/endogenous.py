"""
src/homeostatic_core/endogenous.py

Endogenous activity: full/micro sleep, replay, twitches and pruning (phase 0.10a).

EndogenousActivity turns the stored history of the loop into offline
"sleep" cycles without external input (§7, §8.8). It owns the single
sleep_pressure update formula: accumulation on the medium tick
(n_replayed=0) and relief after a sleep cycle (n_replayed>0). The medium
layer also asks this module whether a sleep cycle is due: full sleep is
triggered by sleep_pressure_trigger, micro-sleep by either an absolute
micro_sleep_pressure_trigger or a planned micro_sleep_interval_ticks
window whose accumulation reached micro_sleep_force_delta. Full sleep
runs replay -> twitches -> consolidate -> prune -> recalibrate; micro
sleep does memory maintenance only, with no twitches.

On phase 0.10a predictor/self_model are None, so replay only selects and
orders events by the §5 replay priority but performs no learning; prune,
consolidate and recalibrate are explicit stubs returning 0. The real model
updates, episodic pruning and calibration arrive in phases 0.10b and 1.x.
"""

__version__ = "1.2.0"
__description__ = "Endogenous activity: sleep gating, cycles, replay, live-g7 twitches, pruning"

import logging
import math
from typing import TYPE_CHECKING, Any, Optional

from homeostatic_core.types import Mode, SleepReport
from homeostatic_core.valence import ValenceComputer

if TYPE_CHECKING:  # Импорт только для подсказок типов, чтобы не тянуть psycopg.
    from homeostatic_core.genome_registry import GenomeRegistry
    from homeostatic_core.state_store import StateRecord, StateStore


# Логгер для модуля
logger = logging.getLogger(__name__)


# Сколько последних записей истории читать перед сортировкой по приоритету.
# Replay выбирает топ-batch из этого окна, а не «первые batch» из истории:
# без окна нельзя отличить «самые важные» события от «самых свежих».
_REPLAY_WINDOW = 1000


class EndogenousActivity:
    """Эндогенная активность: циклы сна, replay, twitches, прунинг (§7, §8.8).

    Класс не читает датчики и не зависит от внешних событий: он работает
    только с уже накопленной историей (state_store) и геномом.

    На 0.10a ``predictor`` и ``self_model`` равны ``None``: replay лишь
    выбирает и упорядочивает события по приоритету §5, но не обучает модель.
    ``training_log`` зарезервирован на будущее (0.10c/Фаза 1), когда появятся
    обучающие тройки с полем ``replay_priority``; сейчас источник replay —
    ``state_store.history()``.
    """

    def __init__(
        self,
        genome: "GenomeRegistry",
        state_store: "StateStore",
        training_log: Optional[Any] = None,
        predictor: Optional[Any] = None,
        self_model: Optional[Any] = None,
    ) -> None:
        """Запоминает зависимости и читает параметры эндогенной активности.

        Все коэффициенты берутся из ``tier_1.endogenous`` генома (§8.8):
        ``kappa_accum``, ``f_saturation``, ``kappa_relief_per_episode``,
        ``micro_sleep_batch``, ``replay_batch``, ``twitch_base``, а также
        четыре триггера сна — ``sleep_pressure_trigger`` (full),
        ``micro_sleep_pressure_trigger``, ``micro_sleep_interval_ticks`` и
        ``micro_sleep_force_delta``. Без чтения триггеров сон запускался бы
        безусловно по таймеру, и гомеостат давления сна был бы инертным.
        Обратите внимание на имя ключа разгрузки: это именно
        ``kappa_relief_per_episode`` (0.0075), а не ``kappa_relief`` —
        опечатка в разы (0.00075) ломает баланс сна.
        """
        params = genome.get_endogenous_params()
        self._kappa_accum = float(params["kappa_accum"])
        self._f_saturation = float(params["f_saturation"])
        self._kappa_relief = float(params["kappa_relief_per_episode"])
        self._micro_sleep_batch = int(params["micro_sleep_batch"])
        self._replay_batch = int(params["replay_batch"])
        self._twitch_base = int(params["twitch_base"])
        # Четыре триггера сна (§8.8). Их читает medium-слой через предикаты
        # ``full_sleep_due`` / ``micro_sleep_due``; сами они состояние не хранят.
        self._sleep_pressure_trigger = float(params["sleep_pressure_trigger"])
        self._micro_sleep_pressure_trigger = float(
            params["micro_sleep_pressure_trigger"]
        )
        self._micro_sleep_interval_ticks = int(params["micro_sleep_interval_ticks"])
        self._micro_sleep_force_delta = float(params["micro_sleep_force_delta"])

        self._state_store = state_store
        # Зарезервированы на будущее (0.10c/Фаза 1); на 0.10a не используются.
        self._training_log = training_log
        self._predictor = predictor
        self._self_model = self_model
        # Приоритет replay — ответственность компонента валентности (§7, §5).
        self._valence = ValenceComputer(genome)

    # ------------------------------------------------------------------
    # Sleep pressure (§8.8) — одна формула, две точки вызова
    # ------------------------------------------------------------------
    def update_sleep_pressure(
        self,
        sp: float,
        F_t: float,
        S_t: float,
        n_replayed: int,
    ) -> float:
        """Обновляет давление сна по формуле §8.8 и возвращает новое значение.

        sp_{t+1} = clip(sp_t + kappa_accum·(1 + F_cap + S_t) − kappa_relief·n, 0, 1),
        где F_cap = min(F_t, f_saturation) — насыщение: очень большая свободная
        энергия не ускоряет накопление сверх предела.

        Две точки вызова (§8.8):
        - medium tick: накопление, ``n_replayed=0``;
        - сработавший сон (gated в medium или ручной ``sleep_cycle`` фасада):
          разгрузка, ``n_replayed>0`` (число воспроизведённых эпизодов).
        Метод чистый: он не хранит sp, а лишь вычисляет новое значение.
        """
        f_capped = min(float(F_t), self._f_saturation)
        accumulated = self._kappa_accum * (1.0 + f_capped + float(S_t))
        relieved = self._kappa_relief * int(n_replayed)
        sp_next = float(sp) + accumulated - relieved
        return max(0.0, min(1.0, sp_next))

    # ------------------------------------------------------------------
    # Триггеры сна (§8.8) — чистые предикаты, состояние хранит medium-слой
    # ------------------------------------------------------------------
    def full_sleep_due(self, sp: float) -> bool:
        """Пора ли запускать full sleep по абсолютному давлению сна (§8.8).

        Полноценный сон в не-PROTECTION режимах запускается, когда давление
        сна достигает ``sleep_pressure_trigger`` (геном: 0.55). До порога
        medium-тик продолжает только накапливать sp — сон не «по таймеру».
        Метод чистый: он ничего не разгружает и не запоминает.
        """
        return float(sp) >= self._sleep_pressure_trigger

    def micro_sleep_due(
        self,
        sp: float,
        ticks_since_last: int,
        sp_delta_since_last: float,
    ) -> bool:
        """Пора ли запускать micro-sleep в PROTECTION (§8.8).

        Micro-sleep (обслуживание памяти без twitches) срабатывает, если
        выполнено ЛЮБОЕ из условий:
        - абсолютный форс-порог: ``sp >= micro_sleep_pressure_trigger``
          (геном: 0.65) — давление сна вышло за допустимый уровень;
        - плановый интервал: с прошлого micro-sleep прошло не меньше
          ``micro_sleep_interval_ticks`` medium-тиков (геном: 500) И за это
          время sp выросло минимум на ``micro_sleep_force_delta``
          (геном: 0.10) — сон оправдан накоплением, а не просто счётчиком.

        Второе условие не даёт «спать впустую» при низкой нагрузке, когда
        давление почти не растёт. Метод чистый: состояние (сколько тиков и
        каким был sp после прошлого сна) хранит medium-слой.
        """
        if float(sp) >= self._micro_sleep_pressure_trigger:
            return True
        return (
            int(ticks_since_last) >= self._micro_sleep_interval_ticks
            and float(sp_delta_since_last) >= self._micro_sleep_force_delta
        )

    # ------------------------------------------------------------------
    # Цикл сна
    # ------------------------------------------------------------------
    def sleep_cycle(
        self,
        mode: Mode = Mode.STABILITY,
        exploration_gain: Optional[float] = None,
    ) -> SleepReport:
        """Выполняет один цикл сна для режима и возвращает отчёт.

        В PROTECTION — только micro-sleep (обслуживание памяти, без twitches),
        иначе — full sleep. Дефолт ``Mode.STABILITY`` выбран специально:
        спокойное состояние по умолчанию даёт полноценный сон (§6).

        ``exploration_gain`` — живой g7 (§4.3), который подаёт medium-слой из
        текущего вектора усилений: число twitches = ``floor(twitch_base · g7)``.
        ``None`` — фолбэк 0.1 (совместимость с вызовами без g7).
        """
        if mode == Mode.PROTECTION:
            return self._micro_sleep()
        return self._full_sleep(exploration_gain)

    def _micro_sleep(self) -> SleepReport:
        """Micro-sleep: только обслуживание памяти, без twitches и внешних эффектов.

        Порядок: replay (маленький батч) -> consolidate -> prune. Twitches здесь
        НЕ вызываются: в PROTECTION активная самогенерация движений запрещена.
        В отчёте ``mode=Mode.PROTECTION`` и ``twitches=0``.
        """
        selected = self._replay(batch=self._micro_sleep_batch)
        consolidated = self._consolidate()
        pruned = self._prune()
        report = SleepReport(
            mode=Mode.PROTECTION,
            replayed=len(selected),
            twitches=0,
            pruned=pruned,
            consolidated=consolidated,
        )
        logger.debug("Micro sleep: replayed=%s pruned=%s", report.replayed, report.pruned)
        return report

    def _full_sleep(self, exploration_gain: Optional[float] = None) -> SleepReport:
        """Full sleep: replay -> twitches -> consolidate -> prune -> recalibrate.

        ``replay`` берёт полный батч (``replay_batch``), затем идут twitches
        (самогенерация движений, §4.3), консолидация, прунинг и перекалибровка.
        В отчёте ``mode=Mode.STABILITY``. ``exploration_gain`` — живой g7.
        """
        selected = self._replay(batch=self._replay_batch)
        twitches = self._twitches(exploration_gain)
        consolidated = self._consolidate()
        pruned = self._prune()
        calibration_error = self._recalibrate()
        report = SleepReport(
            mode=Mode.STABILITY,
            replayed=len(selected),
            twitches=twitches,
            pruned=pruned,
            consolidated=consolidated,
            calibration_error=calibration_error,
        )
        logger.debug(
            "Full sleep: replayed=%s twitches=%s", report.replayed, report.twitches
        )
        return report

    # ------------------------------------------------------------------
    # Replay (§5) и twitches (§4.3)
    # ------------------------------------------------------------------
    def _replay(self, batch: int) -> list["StateRecord"]:
        """Воспроизводит топ-``batch`` событий истории по приоритету §5.

        Приоритет: ``|v| · 0.5^(age/half_life) · (1 + S)``, где ``half_life`` —
        дефолт ``ValenceComputer.replay_priority`` (1000), ``age = now − tick``
        (``now`` — самый новый tick в окне), ``S = 0.0`` (в StateRecord поля
        surprise нет — заглушка 0.10a).

        Важно: метод сначала ЧИТАЕТ широкое окно истории, затем СОРТИРУЕТ по
        приоритету и только потом отрезает ``batch``. Поэтому он берёт именно
        «самые важные» события, а не «первые batch» из выдачи истории.
        Возвращает список выбранных записей (длину используют вызывающие).
        """
        if int(batch) <= 0:
            return []
        records = self._state_store.history(limit=_REPLAY_WINDOW)
        if not records:
            return []

        # Текущий момент — самый новый tick в окне: у него возраст 0.
        now = max(int(record.tick) for record in records)

        ranked = sorted(
            records,
            key=lambda record: self._valence.replay_priority(
                record.valence, now - int(record.tick), 0.0
            ),
            reverse=True,
        )
        selected = ranked[: int(batch)]

        if self._predictor is not None or self._self_model is not None:
            # На 0.10a моделей нет; здесь появятся обновления (0.10c+/Фаза 1).
            logger.debug("Replay would train models on %s events", len(selected))

        logger.debug("Replay selected %s of %s events", len(selected), len(records))
        return selected

    def _twitches(self, exploration_gain: Optional[float] = None) -> int:
        """Число twitches по §4.3: ``floor(twitch_base · g7)``, но не меньше 1.

        ``exploration_gain`` — это живой g7 (§4.3), который подаёт medium-слой
        из текущего вектора усилений. ``None`` → фолбэк 0.1 (совпадает с
        ``gain_bounds.exploration_gain.init``) для вызовов ``sleep_cycle`` без
        g7. ``max(1, …)`` гарантирует, что full sleep всегда даст хотя бы один
        twitch (иначе ``test_full_sleep_has_twitches`` был бы хрупким при g7=0).

        Это ЕДИНСТВЕННАЯ реализация формулы §4.3: дубль
        ``GainSystem.get_twitch_count`` удалён, чтобы не было двух версий
        одной формулы (раньше работала «неверная» — с хардкодом g7=0.1).
        Генерация самих движений и обучение на них — Фаза 1.3.
        """
        g7 = 0.1 if exploration_gain is None else float(exploration_gain)
        count = math.floor(self._twitch_base * g7)
        return max(1, count)

    # ------------------------------------------------------------------
    # Заглушки 0.10a (реальная логика — 0.10c+/Фаза 3)
    # ------------------------------------------------------------------
    def _prune(self) -> int:
        """Прунинг событий: заглушка 0.10a, всегда возвращает 0.

        Настоящий прунинг пометит ``hc_episodic_events.consolidated`` (V008)
        для маловажных событий, НЕ удаляя их (§0.5, принцип #26: история
        append-only). Пока таблица не подключена, ничего не меняем.
        """
        return 0

    def _consolidate(self) -> int:
        """Консолидация памяти: заглушка 0.10a, всегда возвращает 0.

        Семантическая память (V009) появится в Фазе 3; на 0.10a консолидировать
        нечего.
        """
        return 0

    def _recalibrate(self) -> float:
        """Перекалибровка: заглушка 0.10a, всегда возвращает 0.0.

        CalibrationTracker (0.9b) подключается в 0.10b/0.10c; на 0.10a ошибки
        калибровки нет, поэтому 0.0 (честнее, чем фиктивное число).
        """
        return 0.0


__all__ = ["EndogenousActivity"]
