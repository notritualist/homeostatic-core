"""
src/homeostatic_core/__init__.py

Public entry point of the homeostatic-core package (stage 0.10c facade).

The package exposes the shared data types and the top-level facade
``HomeostaticCore``. The facade wires every component of the loop (genome,
stores, gains, modes, trust, co-regulation, valence, controller, endogenous
activity, the three layers, the coordinator and the daemon) behind a small
public API: observe/tick/fast_tick/sleep_cycle, state read-outs (state, gains,
valence, mode, prediction errors), caregiver events, start/stop and genome
export.

``import homeostatic_core`` stays lightweight: the facade performs every heavy
import (psycopg, sensors, layers) lazily inside ``HomeostaticCore.__init__``, so
a bare import pulls only ``types`` and ``version``.
"""

import logging
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Optional

from .errors import ConfigError, ReadOnlyError, StorageError
from .types import (
    ACTIVE_ACTIONS,
    RESERVED_ACTIONS,
    Action,
    CoreAction,
    GainVector,
    GenomeTier,
    Mode,
    PredictionError,
    ShieldResult,
    SleepReport,
    StateVector,
    Triplet,
    Valence,
    ValenceLabel,
)
from .version import __version__

__description__ = "Homeostatic core package"

# Логгер для модуля фасада
logger = logging.getLogger(__name__)


def _resolve_config_path(
    config_dir: str | None, filename: str, default_path: Any
) -> str:
    """Возвращает путь к конфигу: из config_dir, иначе встроенный по умолчанию.

    Если ``config_dir`` задан и содержит ``filename`` — берём его; иначе
    откатываемся на встроенный путь пакета. Так фасад работает и с внешним
    каталогом конфигов, и «из коробки».
    """
    if config_dir:
        candidate = Path(config_dir) / filename
        if candidate.is_file():
            return str(candidate)
    return str(default_path)


def _build_interoception_drivers(db: Any) -> Any:
    """Свежий набор драйверов; storage_health привязывается к БД, если она есть.

    Без БД ``storage_health`` возвращает ``missing`` (менеджер → hold_last 0.0,
    НЕ PROTECTION): «датчика нет» — не угроза. С БД — выполняет write_probe по
    append-only истории (§9.4, Фаза 0), закрывая Tier-0 инвариант
    ``storage_integrity``.
    """
    from .interoception.drivers import build_default_drivers
    from .interoception.drivers.storage_health import StorageHealthDriver

    drivers = build_default_drivers()
    if db is not None:
        drivers["storage_health"] = StorageHealthDriver(db=db)
    return drivers


@dataclass
class _MemoryRecord:
    """Запись in-memory истории (аналог StateRecord без склада БД).

    Содержит ровно те поля, которые читают слои и фасад: id, tick, векторы
    h/g, F_t, валентность, режим, PE, тип события, родителя и метаданные.
    """

    id: int
    tick: int
    h: StateVector
    g: GainVector
    F_t: float
    valence: Valence
    mode: Mode
    pe: PredictionError
    event_type: str
    parent_id: Optional[int] = None
    metadata: Optional[dict[str, Any]] = None


class _InMemoryStateStore:
    """Лёгкий append-only журнал в памяти для запуска без БД.

    Полностью повторяет контракт StateStore, который используют слои:
    ``write / read_full_latest / read_latest / read_at / history / count /
    rollback``. Нужен, чтобы ``HomeostaticCore(db_config=None)`` работал без
    PostgreSQL (демо и лёгкий запуск). Откат запрещён при ``prod_mode=True``,
    как и в StateStore (§0.5).
    """

    def __init__(self, prod_mode: bool = True) -> None:
        self._prod = prod_mode
        self._records: list[_MemoryRecord] = []
        self._next_id = 1

    @property
    def prod_mode(self) -> bool:
        """True, если журнал в боевом режиме (откат запрещён)."""
        return self._prod

    def write(
        self,
        tick: int,
        h: StateVector,
        g: GainVector,
        F_t: float,
        valence: Valence,
        mode: Mode,
        pe: Optional[PredictionError] = None,
        event_type: str = "medium",
        metadata: Optional[dict[str, Any]] = None,
        parent_id: Optional[int] = None,
    ) -> int:
        """Дописывает версию и возвращает её id. ``pe`` никогда не None."""
        if pe is None:
            pe = PredictionError(0.0, 0.0)
        record = _MemoryRecord(
            id=self._next_id,
            tick=int(tick),
            h=h,
            g=g,
            F_t=float(F_t),
            valence=valence,
            mode=mode,
            pe=pe,
            event_type=event_type,
            parent_id=parent_id,
            metadata=metadata,
        )
        self._records.append(record)
        self._next_id += 1
        return record.id

    def read_full_latest(self) -> Optional[_MemoryRecord]:
        """Последняя запись или None, если журнал пуст."""
        return self._records[-1] if self._records else None

    def read_latest(self) -> Optional[tuple[int, StateVector]]:
        """(id, h_t) последней записи или None."""
        record = self.read_full_latest()
        return None if record is None else (record.id, record.h)

    def read_at(self, version_id: int) -> Optional[StateVector]:
        """Вектор состояния записи с данным id или None."""
        for record in self._records:
            if record.id == version_id:
                return record.h
        return None

    def history(self, limit: int = 100) -> list[_MemoryRecord]:
        """Последние записи, новые первыми (как StateStore.history)."""
        if limit <= 0:
            raise ValueError(f"history limit must be positive, got {limit}")
        return list(reversed(self._records))[:limit]

    def count(self) -> int:
        """Общее число записей."""
        return len(self._records)

    def rollback(self, version_id: int) -> StateVector:
        """Append-only откат (только при prod_mode=False), как StateStore."""
        if self._prod:
            logger.warning(
                "In-memory rollback of version %s rejected: production mode",
                version_id,
            )
            raise ReadOnlyError(
                "rollback forbidden in production: history is irreversible"
            )
        target = None
        for record in self._records:
            if record.id == version_id:
                target = record
                break
        if target is None:
            raise StorageError(f"state version not found: {version_id}")
        tip = self._records[-1]
        self.write(
            tick=tip.tick + 1,
            h=target.h,
            g=target.g,
            F_t=target.F_t,
            valence=target.valence,
            mode=target.mode,
            pe=target.pe,
            event_type="rollback",
            metadata={"rolled_back_to": version_id, "previous_tip": tip.id},
            parent_id=tip.id,
        )
        return target.h


class HomeostaticCore:
    """Фасад ядра: собирает все компоненты и даёт публичный API (§10.10c).

    Параметры конструктора:

    - ``config_dir`` — каталог с ``genome.yaml`` / ``interoception_config.yaml``
      / ``coregulation_config.yaml``; при None или отсутствии файла берутся
      встроенные конфиги пакета.
    - ``db_config`` — путь к ``postgres_config.yaml``. Если задан — боевой
      ``StateStore``/``ArtifactStore`` на PostgreSQL (схему должен подготовить
      вызывающий: ``CoreDBManager.ensure_schema_ready()``). Если None — лёгкий
      in-memory журнал, БД не нужна (демо/тесты).
    - ``prod_mode`` — True по умолчанию: откат живого состояния запрещён (§0.5).

    Порядок сборки повторяет архитектуру: геном → хранилища → общий
    HeuristicTransition → gains/modes/trust/coreg/valence → интероцепция →
    щит → контроллер → эндогенная активность → слои → координатор → демон.
    """

    def __init__(
        self,
        config_dir: str | None = None,
        db_config: str | None = None,
        prod_mode: bool = True,
    ) -> None:
        # --- Ленивые импорты: `import homeostatic_core` остаётся лёгким. ---
        from .calibration import CalibrationTracker
        from .controller import RuleController
        from .coregulation import CoregulationManager
        from .coregulation import DEFAULT_CONFIG_PATH as _COREG_DEFAULT
        from .daemon import Daemon
        from .endogenous import EndogenousActivity
        from .gains import GainSystem
        from .genome_registry import DEFAULT_GENOME_PATH, GenomeRegistry
        from .interoception.manager import InteroceptionManager
        from .interoception.manager import DEFAULT_CONFIG_PATH as _INTERO_DEFAULT
        from .layers import FastLayer, LayerCoordinator, MediumLayer, SlowLayer
        from .modes import ModeSystem
        from .predictor import HeuristicTransition
        from .trust_scorer import TrustScorer
        from .valence import ValenceComputer
        from .viability_shield import ViabilityShield

        # --- 1. Геном (YAML — источник истины на 0.10c). ---
        genome_path = _resolve_config_path(config_dir, "genome.yaml", DEFAULT_GENOME_PATH)
        genome = GenomeRegistry()
        genome.load_yaml(genome_path)
        errors = genome.validate()
        if errors:
            raise ConfigError("genome validation failed: " + "; ".join(errors))

        # --- 2. Хранилища (БД опциональна). ---
        if db_config:
            from db_manager.db_manager import CoreDBManager
            from .artifact_store import ArtifactStore
            from .state_store import StateStore

            db = CoreDBManager(db_config)
            state_store: Any = StateStore(db, prod_mode=prod_mode)
            artifact_store: Any = ArtifactStore(db)
        else:
            db = None
            state_store = _InMemoryStateStore(prod_mode=prod_mode)
            artifact_store = None

        # --- 2b. Рестарт: читаем последнюю запись журнала (§0.5). ---
        # Живой контур продолжается, а не начинается заново: если на этой БД уже
        # есть история, восстанавливаем tick/g/режим/sleep/ко-регуляцию из неё.
        # Читаем ДО сборки GainSystem (нужен initial_gains) и ДО restore-блока.
        restore_record = state_store.read_full_latest()

        # --- 3. Общий HeuristicTransition (принцип #29: один на щит+контроллер). ---
        heuristic = HeuristicTransition()

        # --- 4. Модуляция и политика. ---
        # initial_gains: g_t продолжается с последнего записанного вектора, а не
        # с дефолтов генома — иначе «разрыв» в усилениях при рестарте.
        gains = GainSystem(
            genome,
            initial_gains=None if restore_record is None else restore_record.g,
        )
        modes = ModeSystem(genome)
        trust = TrustScorer(genome)
        calibration = CalibrationTracker(genome)
        coreg = CoregulationManager(
            _resolve_config_path(config_dir, "coregulation_config.yaml", _COREG_DEFAULT),
            genome=genome,
        )
        valence = ValenceComputer(genome)

        # --- 5. Интероцепция, щит, контроллер, эндогенная активность. ---
        # knee/danger_norm берём из генома (§8.7): viability-секция перестаёт
        # быть мёртвой — её значения реально формируют viability_margin.
        viability = genome.get_viability_params()
        interoception = InteroceptionManager(
            _resolve_config_path(config_dir, "interoception_config.yaml", _INTERO_DEFAULT),
            knee=float(viability["knee"]),
            danger_norm=float(viability["danger_norm"]),
            drivers=_build_interoception_drivers(db),
        )
        shield = ViabilityShield(
            genome, interoception=interoception, heuristic=heuristic
        )
        controller = RuleController(genome, gains, modes, coreg, trust, heuristic)
        endogenous = EndogenousActivity(genome, state_store)

        # --- 6. Слои §0.6. ---
        fast = FastLayer(interoception, shield, genome, gains)
        medium = MediumLayer(controller, valence, shield, endogenous, state_store, genome)
        slow = SlowLayer(endogenous, genome, state_store)

        # --- 7. Координатор потоков и демон-обёртка. ---
        coordinator = LayerCoordinator(
            fast, medium, slow, state_store, genome, gains, modes, coreg
        )
        daemon = Daemon(self, coordinator)

        # --- Ссылки для API, тестов (monkeypatch) и 0.10d (_state_store). ---
        self._config_dir = config_dir
        self._db_config = db_config
        self._prod_mode = prod_mode
        self._genome = genome
        self._db = db
        self._state_store = state_store
        self._artifact_store = artifact_store
        self._heuristic = heuristic
        self._gains = gains
        self._modes = modes
        self._trust = trust
        self._calibration = calibration
        self._coreg = coreg
        self._valence = valence
        self._interoception = interoception
        self._shield = shield
        self._controller = controller
        self._endogenous = endogenous
        self._fast = fast
        self._medium = medium
        self._slow = slow
        self._coordinator = coordinator
        self._daemon = daemon

        self._pe = PredictionError(0.0, 0.0)
        self._last_observation: Optional[dict[str, Any]] = None
        # Наблюдательная дуга §8.3 (Фаза 0): kappa_calibration выводится из внешних
        # наблюдений в observe() и применяется к h на ближайшем medium-тике. Шаг
        # EMA — alpha_observation · g1 (§8.3, §4.3): alpha_observation перестаёт
        # быть мёртвым параметром генома.
        # chi_contradictions НЕ пишется на Фазе 0 (остаётся 0.0): его пишет только
        # contradiction_tracker (Фаза 3). Рассинхрон каналов PE — это производная,
        # он уходит в metadata.pe_channel_divergence, а не в сетпоинт/Tier 0.
        self._alpha_observation = float(genome.get_controller_params()["alpha_observation"])
        # Средняя сигма прошлого тика — сигнал успешной саморегуляции (§8.6):
        # её снижение копит coreg_internalization через advance_internalization.
        self._prev_sigma_mean: Optional[float] = None
        # Последнее числовое наблюдение по каналам (persistence-предиктор).
        self._last_prediction: dict[str, Optional[float]] = {
            "user": None,
            "internet": None,
            "model": None,
        }

        # --- 8. Восстановление контура из журнала при рестарте (§0.5). ---
        # Живой контур не откатывается и не начинается заново: счётчик тиков,
        # усиления, режим, прошлая F, sleep-счётчики и ко-регуляция продолжаются
        # с последней записи. В историю при этом НИЧЕГО не пишем — первая новая
        # запись будет обычным medium-тиком с tick = record.tick + 1.
        if restore_record is not None:
            self._restore_from_record(restore_record)
        else:
            self._tick_counter = 0
            self._pending_kappa = 0.0

        logger.info(
            "HomeostaticCore ready (prod_mode=%s, db=%s)",
            prod_mode,
            "postgres" if db is not None else "in-memory",
        )

    # ------------------------------------------------------------------
    # Счётчик тиков (для слоёв)
    # ------------------------------------------------------------------
    def _next_tick(self) -> int:
        """Монотонно увеличивает и возвращает номер тика."""
        self._tick_counter += 1
        return self._tick_counter

    # ------------------------------------------------------------------
    # Восстановление из журнала (рестарт продолжает контур, §0.5)
    # ------------------------------------------------------------------
    def _restore_from_record(self, record: Any) -> None:
        """Восстанавливает состояние контура из последней записи журнала (§0.5).

        Рестарт ПРОДОЛЖАЕТ контур, а не начинает заново. Переносим счётчик
        тика (фасадный и координатора), режим и гистерезис, прошлую свободную
        энергию (F_hat), раздельные PE-каналы, sleep-счётчики и каналы
        ко-регуляции. В историю НИЧЕГО не пишем: первая новая запись будет
        обычным medium-тиком с ``tick = record.tick + 1``.
        """
        self._tick_counter = int(record.tick)
        # Счётчик тиков координатора (daemon-путь start()/stop()) — ОТДЕЛЬНЫЙ от
        # фасадного: без этого автономные потоки писали бы tick с 1, а не с
        # record.tick + 1, и контур «начинался заново» в фоновом режиме.
        self._coordinator.restore_tick(int(record.tick))
        # Режим и гистерезис: ticks_in_current не персистентен → 0 (влияет лишь
        # на нормализацию T_stable первого тика, не на выбор режима).
        self._modes.restore(record.mode, 0)
        # Прошлая свободная энергия — F_hat шага усилений (§8.1): без неё первый
        # тик дал бы спайк S_t = полный F и поднял arousal_gain.
        self._controller.restore(last_F=float(record.F_t))
        # Раздельные PE-каналы (§0.8) продолжаются с последней записи, а не с 0:
        # фасад (get_prediction_errors), контроллер (PE-бонус G(a)) и medium-слой
        # (пишется в следующую версию) должны видеть те же pe_user/pe_world.
        self._pe = record.pe
        self._controller.record_prediction_error(record.pe)
        self._medium.restore_pe(record.pe)
        # Sleep-счётчики medium-слоя — из последней записи с metadata.slept=True.
        last_sleep = self._find_last_sleep_record()
        if last_sleep is not None:
            sp_after = float(
                (last_sleep.metadata or {}).get("sleep_pressure_after", 0.0)
            )
            self._medium.restore_sleep_counters(
                int(record.tick) - int(last_sleep.tick), sp_after
            )
        # Каналы ко-регуляции — из hc_coregulation_log (V007). Только при живой
        # БД: у _InMemoryStateStore нет таблицы V007 (свежий контур без каналов).
        if self._db is not None:
            self._coreg.restore_from_log(self._db)
        # Пер-переменная интернализация — из metadata последней записи.
        self._coreg.restore_internalization(
            (record.metadata or {}).get("internalization_detail") or {}
        )
        # Наблюдательная дуга §8.3: продолжаем с последней записанной kappa.
        # chi здесь НЕ восстанавливается: на Фазе 0 его никто не пишет (остаётся 0.0).
        self._pending_kappa = float(record.h.kappa_calibration)
        mode_value = record.mode.value if isinstance(record.mode, Mode) else record.mode
        logger.info(
            "HomeostaticCore restored from tick=%s mode=%s (g, F, mode, pe, sleep, coreg)",
            record.tick,
            mode_value,
        )

    def _find_last_sleep_record(self) -> Any:
        """Ищет последнюю запись истории с ``metadata.slept=True`` (§8.8).

        Интервал micro-sleep — сотни тиков, full sleep — тысячи, поэтому
        сканируем ограниченное окно (20 × ``micro_sleep_interval_ticks`` из
        генома). Если записей о сне нет (свежий контур) — возвращаем None,
        и sleep-счётчики остаются дефолтными ``(0, 0)``.
        """
        interval = int(
            self._genome.get_endogenous_params()["micro_sleep_interval_ticks"]
        )
        limit = max(1000, interval * 20)
        for candidate in self._state_store.history(limit=limit):
            if (candidate.metadata or {}).get("slept") is True:
                return candidate
        return None

    # ------------------------------------------------------------------
    # Основной цикл
    # ------------------------------------------------------------------
    def tick(self, now_ts: float | None = None) -> CoreAction:
        """Один medium-тик: ко-регуляция → fast → medium (§0.6, §10.10c).

        Важно: контроллер НЕ вызывается отдельно — ``medium.tick`` сам делает
        ``controller.tick`` (иначе gains шагнули бы дважды). ``medium.tick``
        получает свежий h ПОСЛЕ fast (а не старое h из store), чтобы валентность
        (§5) считала ΔF между medium-тиками.

        ``now_ts`` — физическое время для ко-регуляции (UNIX-секунды); None —
        берём ``time.time()``. Тесты передают детерминированное значение.
        """
        record = self._state_store.read_full_latest()
        h = record.h if record is not None else StateVector()
        now = time.time() if now_ts is None else float(now_ts)

        # Интернализация (§8.6): при успешном снижении средней сигмы с прошлого
        # тика растём в автономии через advance_internalization. Сигнал успеха
        # δΣ = max(0, σ̄_{t-1} − σ̄_t) > 0. Это оживляет coreg_internalization,
        # который иначе застревал в 0 (advance_internalization нигде не звался).
        sigma_mean = (h.sigma_self + h.sigma_user + h.sigma_world) / 3.0
        if self._prev_sigma_mean is not None:
            success = max(0.0, self._prev_sigma_mean - sigma_mean)
            if success > 0.0:
                next_tick = self._tick_counter + 1
                for variable in ("sigma_user", "sigma_self", "sigma_world"):
                    self._coreg.advance_internalization(variable, success, next_tick)
        self._prev_sigma_mean = sigma_mean

        h = self._coreg.update(h, now)  # возвращает replace(h, ...), не мутирует
        # Наблюдательная дуга §8.3: применяем накопленную kappa к реальному h.
        # medium-слой сохранит её (сам меняет только sigma_*/sleep_pressure).
        # chi_contradictions НЕ трогаем (остаётся 0.0 до contradiction_tracker,
        # Фаза 3): иначе |PE_world − PE_user| давал бы ложный Tier-0
        # (coherence_ceiling) при законной асимметрии каналов.
        h = replace(h, kappa_calibration=self._pending_kappa)
        # Один номер тика на оба под-типа: fast и medium — части одного medium-тика
        # (иначе счётчик тиков шагал бы дважды и искажал окна пластичности/dwell).
        tick = self._next_tick()
        h2, _ = self._fast.tick(h, tick)
        return self._medium.tick(h2, tick)

    def fast_tick(self) -> ShieldResult:
        """Один fast-тик: свежая интероцепция + проверка щитом (§0.6)."""
        record = self._state_store.read_full_latest()
        h = record.h if record is not None else StateVector()
        _h2, result = self._fast.tick(h, self._next_tick())
        return result

    def sleep_cycle(self) -> SleepReport:
        """Принудительный цикл сна (§8.8): сон + разгрузка sleep_pressure + запись.

        Автономный (daemon) режим запускает сон по триггерам внутри
        medium-слоя: full — по ``sleep_pressure_trigger``, micro — по
        ``micro_sleep_pressure_trigger`` или (``micro_sleep_interval_ticks`` +
        ``micro_sleep_force_delta``). Этот метод — ЯВНЫЙ ручной вызов «спать
        сейчас»: он не подчиняется gating, всегда выполняет цикл сна в текущем
        режиме, разгружает давление сна на число воспроизведённых эпизодов и
        пишет отдельную версию состояния ``event_type="sleep"``. Возвращает
        отчёт с заполненными ``sleep_pressure_before/after``.
        """
        record = self._state_store.read_full_latest()
        if record is not None:
            h = record.h
            f_t = float(record.F_t)
            gains = record.g
            valence = record.valence
            pe = record.pe
            mode = record.mode
        else:
            h = StateVector()
            f_t = 0.0
            gains = GainVector()
            valence = Valence(0.0, ValenceLabel.NEUTRAL)
            pe = PredictionError(0.0, 0.0)
            mode = self._modes.current()

        sp_before = float(h.sleep_pressure)
        # Живой g7 для числа twitches (§4.3): берём из последней записи/усилений.
        g7 = float(gains.exploration_gain)
        report = self._endogenous.sleep_cycle(mode, exploration_gain=g7)
        sp_after = self._endogenous.update_sleep_pressure(
            sp_before, f_t, 0.0, int(report.replayed)
        )
        report = replace(
            report,
            sleep_pressure_before=sp_before,
            sleep_pressure_after=sp_after,
        )
        # Отдельная sleep-версия: сон — эндогенное событие, оно не смешивается
        # с medium-версией (триплет h_t/action/predicted_next остаётся чистым).
        h2 = replace(h, sleep_pressure=sp_after)
        self._state_store.write(
            self._next_tick(),
            h2,
            gains,
            f_t,
            valence,
            mode,
            pe,
            "sleep",
            metadata={
                "source": "manual",
                "mode": mode.value,
                "replayed": int(report.replayed),
                "twitches": int(report.twitches),
                "sleep_pressure_before": sp_before,
                "sleep_pressure_after": sp_after,
            },
        )
        return report

    # ------------------------------------------------------------------
    # Чтение состояния (последняя консолидированная medium/slow-версия)
    # ------------------------------------------------------------------
    def get_state(self) -> StateVector:
        """Текущий вектор состояния (последняя записанная версия)."""
        record = self._state_store.read_full_latest()
        return record.h if record is not None else StateVector()

    def get_gains(self) -> GainVector:
        """Текущие усиления g_t (из последней записи, иначе из GainSystem)."""
        record = self._state_store.read_full_latest()
        return record.g if record is not None else self._gains.get_all()

    def get_valence(self) -> Valence:
        """Валентность последнего medium-тика (иначе нейтральная)."""
        record = self._state_store.read_full_latest()
        return (
            record.valence
            if record is not None
            else Valence(0.0, ValenceLabel.NEUTRAL)
        )

    def get_mode(self) -> Mode:
        """Текущий режим (из последней записи, иначе из ModeSystem)."""
        record = self._state_store.read_full_latest()
        return record.mode if record is not None else self._modes.current()

    def get_prediction_errors(self) -> PredictionError:
        """Последние раздельные PE_user / PE_world (обновляются observe())."""
        return self._pe

    def get_calibration_errors(self) -> dict[str, float]:
        """Текущие EMA-ошибки калибровки по каналам PE_user / PE_world (§0.8).

        Трекер (CalibrationTracker) обновляется из ``observe()`` внешними
        ошибками. Это read-out для отчёта/лога. Оба канала замкнуты в контур:
        ``kappa_calibration`` берёт ХУДШИЙ из двух EMA
        (``max(err_user, err_world)``, §15.2 — обе метрики с порогом < 0.10),
        поэтому деградация любого канала поднимает позыв к проверке.
        """
        return {
            "pe_user": self._calibration.get_calibration_error_user(),
            "pe_world": self._calibration.get_calibration_error_world(),
        }

    # ------------------------------------------------------------------
    # Ко-регуляция: события каналов
    # ------------------------------------------------------------------
    def register_caregiver(
        self, channel_id: str, reliability: float | None = None
    ) -> None:
        """Регистрирует caregiver (trust=reliability, proximity=1)."""
        self._coreg.register_caregiver(channel_id, reliability)

    def notify_contact(self, channel_id: str) -> None:
        """Контакт с caregiver: сброс сепарации, proximity=1, trust→reliability."""
        self._coreg.on_contact(channel_id)

    def notify_separation(self, channel_id: str) -> None:
        """Разрыв контакта: канал становится неактивным."""
        self._coreg.on_separation(channel_id)

    # ------------------------------------------------------------------
    # Жизненный цикл демона
    # ------------------------------------------------------------------
    def start(self) -> None:
        """Запускает фоновые слои (делегирует в Daemon→LayerCoordinator)."""
        self._daemon.start()

    def stop(self) -> None:
        """Останавливает фоновые слои (делегирует в Daemon→LayerCoordinator)."""
        self._daemon.stop()

    # ------------------------------------------------------------------
    # Наблюдения (внешний референт для trust и PE, §0.8)
    # ------------------------------------------------------------------
    def observe(self, observation: Any, source: str, query_type: str) -> None:
        """Фиксирует внешнее наблюдение: обновляет trust и PE (§0.8, §8.9).

        - ``observation``: число — реальный исход (обновляет trust и PE);
          строка — текст (только сохраняется, без trust/PE: на 0.10c нет
          предиктора текста); иное — ``ValueError``.
        - ``source`` ∈ {"user", "internet", "model"} — КАНАЛ доверия
          (ключ TrustScorer). Ошибка иначе.
        - ``query_type`` ∈ {"factual", "emotional"} — reserved под
          per-query-type trust (0.10d+/Фаза 2); на 0.10c только валидируется
          и сохраняется в ``self._last_observation``, на trust.update НЕ влияет.

        PE считается только для НАБЛЮДАЕМОГО канала: при ``source="user"``
        обновляется ``pe_user`` (``pe_world`` сохраняет прошлое), при
        internet/model — ``pe_world`` (``pe_user`` сохраняет прошлое). Так
        каналы не «протекают» друг в друга (§0.8, принцип #22).
        Метод НЕ трогает ``h.intero_*`` (это fast-слой). Возвращает None.
        """
        if source not in ("user", "internet", "model"):
            raise ValueError(f"unknown observation source: {source!r}")
        if query_type not in ("factual", "emotional"):
            raise ValueError(f"unknown query_type: {query_type!r}")

        if isinstance(observation, (int, float)) and not isinstance(observation, bool):
            observed = float(observation)
            predicted = self._last_prediction.get(source)
            if predicted is not None:
                # Доверие канала: continuous-согласие (PE-подобная шкала).
                self._trust.update(source, predicted, observed, continuous=True)
            if source == "user":
                # Наблюдаем ТОЛЬКО канал user; мир сейчас не наблюдался (None).
                actual_user, actual_world = observed, None
            else:  # internet / model описывают мир
                # Наблюдаем ТОЛЬКО канал world; пользователь сейчас не наблюдался.
                actual_user, actual_world = None, observed
            predicted_user = self._last_prediction.get("user") or 0.0
            predicted_world = self._last_prediction.get("model")
            if predicted_world is None:
                predicted_world = self._last_prediction.get("internet") or 0.0
            # Канал-источник наблюдения мира определяет вес доверия (§8.9):
            # при source="internet" PE_world взвешивается w^{internet}, при
            # "model" — w^{model}. Раньше здесь был хардкод "model", из-за чего
            # trust["internet"] (и параметр initial_internet) обновлялся, но
            # никогда не читался (write-only канал). Для user-наблюдения мир не
            # наблюдался (actual_world=None), поэтому вес мира не используется.
            world_source = "model" if source == "user" else source
            self._pe = self._medium.record_prediction_errors(
                {"user": predicted_user, "world": predicted_world},
                actual_user,
                actual_world,
                world_source=world_source,
            )
            # Калибровка §0.8: кормим трекер ТОЛЬКО наблюдавшимся каналом,
            # чтобы PE_user и PE_world не смешивались (принцип #22 расщеплён).
            if source == "user":
                self._calibration.record_pe_user(self._pe.pe_user)
            else:  # internet / model — канал мира
                self._calibration.record_pe_world(self._pe.pe_world)
            # Наблюдательная дуга §8.3: из внешнего референта выводим целевое
            # значение kappa_calibration — ХУДШИЙ из двух каналов калибровки. Оно
            # применяется к h на ближайшем medium-тике (см. tick()).
            # chi_contradictions на Фазе 0 НЕ выводится: это поле пишет только
            # contradiction_tracker (Фаза 3). Рассинхрон каналов PE — производная,
            # её medium-слой пишет в metadata.pe_channel_divergence, а не в h.
            # §4.3: learning rate наблюдательной дуги = alpha_observation·g1, и при
            # arousal_gain (g3) > 0.7 он удваивается (Фаза 0: δΣ-обновление kappa).
            # g2 (action/policy precision) сюда НЕ входит — её потребители Фаза 1/2.
            gains_now = self._gains.get_all()
            alpha_obs = min(1.0, self._alpha_observation * gains_now.sensory_precision)
            if gains_now.arousal_gain > 0.7:
                alpha_obs = min(1.0, alpha_obs * 2.0)
            # Худший из двух каналов определяет позыв к проверке (§15.2: обе
            # метрики калибровки имеют порог < 0.10). Раньше в контур был замкнут
            # только мир — пользовательский EMA оставался сиротой (write-only).
            target_kappa = max(
                self._calibration.get_calibration_error_user(),
                self._calibration.get_calibration_error_world(),
            )
            self._pending_kappa += alpha_obs * (target_kappa - self._pending_kappa)
            self._last_prediction[source] = observed
        elif isinstance(observation, str):
            # Текст: trust/PE не обновляем — только сохраняем наблюдение.
            pass
        else:
            raise ValueError(
                f"unsupported observation type: {type(observation).__name__}"
            )

        self._last_observation = {
            "observation": observation,
            "source": source,
            "query_type": query_type,
        }
        return None

    # ------------------------------------------------------------------
    # Экспорт генома (Фаза 0.10c; протокол репродукции — Фаза 3)
    # ------------------------------------------------------------------
    def export_genome(self) -> dict[str, Any]:
        """Возвращает полную копию генома как обычный словарь."""
        return self._genome.export()


__all__ = [
    "HomeostaticCore",
    "__version__",
    "ACTIVE_ACTIONS",
    "RESERVED_ACTIONS",
    "Action",
    "CoreAction",
    "GainVector",
    "GenomeTier",
    "Mode",
    "PredictionError",
    "ShieldResult",
    "SleepReport",
    "StateVector",
    "Triplet",
    "Valence",
    "ValenceLabel",
]
