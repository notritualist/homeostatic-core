"""
src/homeostatic_core/genome_registry.py

Read-only access to the three-tier genome of the agent.

The genome is the "constitution" of the loop: Tier 0 invariants, Tier 1
setpoints, gains, plasticity windows and predictive goals, and Tier 2 slots
reserved for later phases. GenomeRegistry parses configs/genome.yaml (or
loads the same genome from PostgreSQL), freezes it after the first load,
validates its structure explicitly and exposes typed read-only getters.
No setter is provided: runtime code can only read the genome.

Storage note (phase 0.5): save_to_db writes six logical rows
(version, generation, tier_0, tier_1, tier_2, ontogeny) into the table
homeostatic_core.hc_genome_registry (V002). The column tier is a technical
NOT NULL filler for version/generation, not a semantic Tier 0.
"""

__version__ = "1.6.0"
__description__ = "Read-only three-tier genome registry with explicit validation and phase_gate markers"

import copy
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

import yaml
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from homeostatic_core.errors import ConfigError, NotLoadedError, ReadOnlyError
from homeostatic_core.invariants import _OPS, check_all
from homeostatic_core.types import ACTIVE_ACTIONS, GainVector, StateVector

if TYPE_CHECKING:  # Импорт только для подсказок типов, чтобы не тянуть БД зря.
    from db_manager.db_manager import CoreDBManager


# Логгер для этого модуля
logger = logging.getLogger(__name__)


# Конфиги ядра лежат внутри пакета, а не в корневом configs/.
# Путь вычисляется от файла модуля, поэтому работает и в editable-установке.
DEFAULT_GENOME_PATH = Path(__file__).resolve().parent / "configs" / "genome.yaml"

# Полное имя таблицы: схема указывается всегда, чтобы поведение не зависело
# от search_path конкретного подключения.
_TABLE = "homeostatic_core.hc_genome_registry"

# Соответствие верхнеуровневых секций генома и колонки tier в V002.
# version/generation получают 0 как минимальное NOT NULL-заполнение.
# Это НЕ семантический Tier 0: generation меняется через протокол
# репродукции по смыслу, но не потому, что здесь стоит ноль.
_SECTION_TIERS = {
    "version": 0,
    "generation": 0,
    "tier_0": 0,
    "tier_1": 1,
    "tier_2": 2,
    "ontogeny": 1,
}

# Семь групп приоритетов Tier 0 (§10.2). Все обязаны присутствовать.
_PRIORITY_GROUPS = (
    "tier0_intero",
    "resource",
    "calibration",
    "coregulation",
    "proprioception",
    "epistemic",
    "exploration",
)

# Допустимые внешние референты предсказательных целей (§0.9).
_REFERENTS = frozenset(
    {"task_outcome", "own_trajectory", "cross_validation", "external_outcome"}
)

# Обязательные параметры эндогенной активности (§8.8).
# Здесь перечислены ВСЕ ключи, которые реально читает EndogenousActivity:
# коэффициенты накопления/разгрузки/батчи плюс четыре триггера сна. Если
# параметр объявлен в геноме, но отсутствует в этом списке, его забывают
# потреблять; наличие здесь ловит и обратную ошибку — «код читает ключ,
# которого нет в геноме».
_REQUIRED_ENDOGENOUS = (
    "kappa_accum",
    "f_saturation",
    "kappa_relief_per_episode",
    "replay_batch",
    "twitch_base",
    "sleep_pressure_trigger",
    "micro_sleep_interval_ticks",
    "micro_sleep_batch",
    "micro_sleep_pressure_trigger",
    "micro_sleep_force_delta",
)

# Значения по умолчанию для четырёх слотов репродукции (Фаза 3).
_REPRODUCTION_DEFAULTS = {
    "tier_2.reproduction.intent": 0.0,
    "tier_2.reproduction.participants": [],
    "tier_2.reproduction.commitment": 0.0,
    "tier_2.reproduction.abandonment_threshold": 0.2,
}


def _is_number(value: Any) -> bool:
    """True для int/float, но не для bool (bool — подкласс int в Python)."""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _number_or_none(value: Any) -> float | None:
    """Возвращает float для int/float (кроме bool), иначе None.

    Помощник нужен валидатору: он превращает произвольное значение из YAML
    в число либо в None, после чего проверка ``is None`` сужает тип и
    позволяет безопасно сравнивать величины без Optional-операндов.
    """
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return None


def _as_mapping(value: Any, path: str) -> dict[str, Any]:
    """Проверяет, что значение — словарь; иначе ConfigError с путём.

    Так геттеры и валидатор не падают с невнятным AttributeError, а
    сообщают, в какой именно секции генома лежит значение неверного типа.
    """
    if not isinstance(value, dict):
        raise ConfigError(
            f"{path} must be a mapping, got {type(value).__name__}"
        )
    return value


@dataclass
class InvariantSpec:
    """Описание одного инварианта Tier 0.

    Поля читаются из ``tier_0.invariants``: имя, имя поля StateVector,
    оператор сравнения, порог и сообщение о нарушении. Объект не хранит
    состояние контура — он умеет только проверить один вектор ``h``.
    """

    name: str
    param: str
    operator: str
    threshold: float
    message: str

    def check(self, h: StateVector) -> bool:
        """Проверяет инвариант на конкретном векторе состояния.

        Оператор ищется в фиксированном словаре ``_OPS`` (из invariants.py).
        Неизвестный оператор — ``ConfigError``. Неизвестное поле StateVector
        даёт ``AttributeError`` на ``getattr``; он тоже превращается в
        ``ConfigError``, чтобы опечатка в геноме не выглядела как случайное
        падение, а была явной ошибкой конфигурации.
        """
        op = _OPS.get(self.operator)
        if op is None:
            raise ConfigError(
                f"unknown invariant operator {self.operator!r} in {self.name!r}"
            )
        try:
            value = getattr(h, self.param)
        except AttributeError as exc:
            raise ConfigError(
                f"unknown StateVector field {self.param!r} in invariant {self.name!r}"
            ) from exc
        try:
            return bool(op(float(value), float(self.threshold)))
        except (TypeError, ValueError) as exc:
            raise ConfigError(
                f"invariant {self.name!r} cannot compare {self.param!r}"
            ) from exc


@dataclass
class SetpointSpec:
    """Полоса сетпоинта: имя, минимум и максимум."""

    name: str
    min_val: float
    max_val: float


@dataclass
class GainSpec:
    """Границы и параметры динамики одного gain-параметра."""

    name: str
    min_val: float
    max_val: float
    init: float
    tau: float


@dataclass
class PlasticityWindow:
    """Окно пластичности в тиках.

    ``close_tick = None`` означает открытое окно (в YAML это ``close: null``).
    Ноль здесь был бы противоположным смыслом — «закрыто с нулевого тика».
    """

    name: str
    open_tick: int
    close_tick: Optional[int]
    rate_multiplier: float


@dataclass
class PredictiveGoal:
    """Предсказательная цель с внешним референтом (§0.9)."""

    name: str
    target_variable: str
    referent: str
    note: str


class GenomeRegistry:
    """Read-only реестр трёхъярусного генома.

    Инстанс загружается ровно один раз: либо из YAML (``load_yaml``), либо
    из PostgreSQL (``load_from_db``). Повторная загрузка запрещена и бросает
    ``ReadOnlyError`` — это и есть runtime-immutability Tier 0/1. После
    загрузки доступны только геттеры; сеттеров нет по дизайну.

    ``validate()`` — отдельный явный шаг: ``load_yaml`` только парсит файл
    и не падает на структурных проблемах, чтобы вызывающий код сам решил,
    когда проверять геном (обычно сразу после загрузки, до старта контура).
    """

    def __init__(self) -> None:
        # Внутренний словарь генома. Наружу отдаётся только через deepcopy
        # или через новые dataclass-объекты, чтобы никто не мог его изменить.
        self._data: dict[str, Any] = {}
        # Флаг «уже загружен»: после True любой load_* запрещён.
        self._loaded = False
        # Флаг «заморожен»: на 0.5 это заготовка для Фазы 3, поведение
        # загрузки она не меняет. Нужна, чтобы API не менялся позже.
        self._frozen = False

    @property
    def is_loaded(self) -> bool:
        """True, если геном уже загружен и доступен только для чтения."""
        return self._loaded

    @property
    def is_frozen(self) -> bool:
        """True, если вызван ``freeze()`` (флаг для будущей Фазы 3)."""
        return self._frozen

    def ensure_loaded(self) -> None:
        """Проверяет, что геном загружен; иначе ``NotLoadedError``.

        Каждый публичный геттер и ``validate`` вызывают этот метод первой
        строкой. Без него обращение к ``self._data["..."]`` падало бы
        невнятным KeyError вместо явной ошибки порядка инициализации.
        """
        if not self._loaded:
            raise NotLoadedError(
                "genome registry is not loaded: "
                "call load_yaml() or load_from_db() first"
            )

    # ------------------------------------------------------------------
    # Загрузка и сохранение
    # ------------------------------------------------------------------
    def load_yaml(self, path: str | Path | None = None) -> None:
        """Загружает геном из YAML-файла строго один раз за жизнь инстанса.

        ``path=None`` означает ``DEFAULT_GENOME_PATH`` (configs/genome.yaml
        внутри пакета). Второй вызов ``load_yaml`` — даже с тем же путём —
        бросает ``ReadOnlyError``: инстанс уже «застыл».

        Метод только парсит YAML. Структурные проблемы (нет ``tier_0``,
        ``min > max`` и т.п.) здесь не проверяются — для этого есть
        отдельный ``validate()``. Ошибки чтения файла, синтаксиса YAML и
        корня-не-словаря превращаются в ``ConfigError``.
        """
        if self._loaded:
            raise ReadOnlyError(
                "genome registry is already loaded: instance is read-only"
            )

        resolved = Path(path) if path is not None else DEFAULT_GENOME_PATH
        if not resolved.is_file():
            raise ConfigError(f"genome file not found: {resolved}")

        try:
            with resolved.open("r", encoding="utf-8") as stream:
                data = yaml.safe_load(stream)
        except yaml.YAMLError as exc:
            raise ConfigError(f"invalid genome YAML in {resolved}: {exc}") from exc
        except OSError as exc:
            raise ConfigError(f"cannot read genome file {resolved}: {exc}") from exc

        if not isinstance(data, dict):
            raise ConfigError(
                f"genome YAML root must be a mapping, got {type(data).__name__}"
            )

        self._data = data
        self._loaded = True
        logger.info("Genome loaded from YAML: %s", resolved)

    def load_from_db(
        self,
        db: "CoreDBManager",
        generation: int | None = None,
    ) -> None:
        """Загружает геном из ``hc_genome_registry`` (V002), строго один раз.

        ``generation=None`` означает «взять максимальное поколение в таблице».
        Явное число выбирает строки конкретного поколения. После сборки
        секций проверяется консистентность: значение ``generation`` внутри
        секции обязано совпадать с поколением-меткой строк. Иначе —
        ``ConfigError`` (защита от рассинхрона «в колонке 2, в геноме 1»).
        """
        if self._loaded:
            raise ReadOnlyError(
                "genome registry is already loaded: instance is read-only"
            )

        with db.connect() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                if generation is None:
                    cur.execute(f"SELECT MAX(generation) AS gen FROM {_TABLE}")
                    header = cur.fetchone()
                    if header is None or header["gen"] is None:
                        raise ConfigError("genome registry table is empty")
                    generation = int(header["gen"])

                cur.execute(
                    f"SELECT param_path, value FROM {_TABLE} WHERE generation = %s",
                    (generation,),
                )
                rows = cur.fetchall()

        if not rows:
            raise ConfigError(f"no genome rows for generation {generation}")

        data = {str(row["param_path"]): row["value"] for row in rows}
        stored_generation = data.get("generation")
        if stored_generation != generation:
            raise ConfigError(
                "genome generation mismatch after DB load: "
                f"column generation={generation!r}, "
                f"section generation={stored_generation!r}"
            )

        self._data = data
        self._loaded = True
        logger.info(
            "Genome loaded from DB: generation=%s rows=%s", generation, len(rows)
        )

    def save_to_db(
        self,
        db: "CoreDBManager",
        provenance: str = "initial",
        generation: int = 1,
    ) -> None:
        """Сохраняет загруженный геном в ``hc_genome_registry`` (V002).

        Пишутся шесть логических строк: ``version``, ``generation``,
        ``tier_0``, ``tier_1``, ``tier_2``, ``ontogeny``. Все шесть UPSERT'ов
        выполняются в одной транзакции, ``provenance`` и ``generation``
        одинаковы для всех строк. Это метки V002, а не записи журнала
        ``hc_genome_log`` (V003) — журнал изменений появится в Фазе 3.

        Колонка ``tier`` для ``version``/``generation`` равна 0 как
        минимальное техническое заполнение NOT NULL-поля, а НЕ как
        семантический Tier 0. ``generation`` меняется через протокол
        репродукции по смыслу, но это не следует из значения 0.

        Перед записью проверяется, что аргумент ``generation`` совпадает с
        ``generation`` внутри загруженного генома. Рассинхрон «в YAML одно,
        в БД другое» — ``ConfigError``.
        """
        self.ensure_loaded()

        genome_generation = self._data.get("generation")
        if genome_generation != generation:
            raise ConfigError(
                "genome generation mismatch: "
                f"YAML has {genome_generation!r}, save_to_db got {generation!r}"
            )

        missing = [key for key in _SECTION_TIERS if key not in self._data]
        if missing:
            raise ConfigError(
                f"cannot save incomplete genome, missing sections: {missing}"
            )

        rows = [
            (param_path, tier, Jsonb(self._data[param_path]), provenance, generation)
            for param_path, tier in _SECTION_TIERS.items()
        ]
        sql = f"""
            INSERT INTO {_TABLE} (param_path, tier, value, provenance, generation)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (param_path) DO UPDATE SET
                tier = EXCLUDED.tier,
                value = EXCLUDED.value,
                provenance = EXCLUDED.provenance,
                generation = EXCLUDED.generation,
                updated_at = NOW()
        """

        with db.connect() as conn:
            with conn.cursor() as cur:
                cur.executemany(sql, rows)

        logger.info(
            "Genome saved to DB: provenance=%s generation=%s rows=%s",
            provenance,
            generation,
            len(rows),
        )

    def freeze(self) -> None:
        """Помечает реестр как замороженный (заготовка для Фазы 3).

        На этапе 0.5 это no-op по поведению: загрузка и так one-shot, а
        ``_data`` никто не мутирует. Флаг ``_frozen`` нужен, чтобы API и
        тесты уже знали о будущем состоянии, когда Tier 2 начнёт меняться
        через протокол свидетельств.
        """
        if self._frozen:
            return
        self._frozen = True
        logger.info("Genome registry marked as frozen")

    # ------------------------------------------------------------------
    # Валидация структуры
    # ------------------------------------------------------------------
    def validate(self) -> list[str]:
        """Проверяет структуру загруженного генома и возвращает ошибки.

        Возвращает список человекочитаемых сообщений; пустой список значит
        «геном корректен». Метод НЕ бросает исключений на структурных
        проблемах (отсутствующая секция, ``min > max``, неизвестный оператор
        и т.п.) — это позволяет вызывающему коду собрать сразу все дефекты.

        ``load_yaml`` намеренно не вызывает ``validate``: валидация — явный
        шаг вызывающего. ``ensure_loaded`` вызывается, чтобы нельзя было
        валидировать пустой инстанс.
        """
        self.ensure_loaded()
        errors: list[str] = []

        self._validate_header(errors)
        self._validate_tier_0(errors)

        tier_1 = self._data.get("tier_1")
        if not isinstance(tier_1, dict):
            errors.append("tier_1 section is missing or not a mapping")
            tier_1 = {}

        self._validate_setpoints(errors, tier_1)
        self._validate_gain_bounds(errors, tier_1)
        self._validate_knees(errors, tier_1)
        self._validate_simple_sections(errors, tier_1)
        self._validate_controller(errors, tier_1)
        self._validate_trust(errors, tier_1)
        self._validate_fallback(errors, tier_1)
        self._validate_endogenous(errors, tier_1)
        self._validate_yoked(errors, tier_1)
        self._validate_predictive_goals(errors, tier_1)
        self._validate_prediction_error(errors, tier_1)
        self._validate_phase_gate(errors, tier_1)
        self._validate_tier_2(errors)
        self._validate_ontogeny(errors)

        if errors:
            logger.warning("Genome validation found %s problem(s)", len(errors))
        return errors

    def _validate_header(self, errors: list[str]) -> None:
        """Проверяет верхнеуровневые version/generation: целые и >= 1."""
        version = _number_or_none(self._data.get("version"))
        if version is None or int(version) != version or version < 1:
            errors.append("version must be an integer >= 1")
        generation = _number_or_none(self._data.get("generation"))
        if generation is None or int(generation) != generation or generation < 1:
            errors.append("generation must be an integer >= 1")

    def _validate_tier_0(self, errors: list[str]) -> None:
        """Проверяет инварианты и семь групп приоритетов Tier 0."""
        tier_0 = self._data.get("tier_0")
        if not isinstance(tier_0, dict):
            errors.append("tier_0 section is missing or not a mapping")
            return

        invariants = tier_0.get("invariants")
        if not isinstance(invariants, list) or not invariants:
            errors.append("tier_0.invariants must be a non-empty list")
        else:
            known_fields = set(StateVector.field_names())
            for index, item in enumerate(invariants):
                prefix = f"tier_0.invariants[{index}]"
                if not isinstance(item, dict):
                    errors.append(f"{prefix} must be a mapping")
                    continue
                for key in ("name", "param", "operator", "threshold", "message"):
                    if key not in item:
                        errors.append(f"{prefix} missing {key!r}")
                op = item.get("operator")
                if op is not None and op not in _OPS:
                    errors.append(f"{prefix} has unknown operator {op!r}")
                param = item.get("param")
                if isinstance(param, str) and param not in known_fields:
                    errors.append(
                        f"{prefix} references unknown StateVector field {param!r}"
                    )
                threshold = item.get("threshold")
                if "threshold" in item and not _is_number(threshold):
                    errors.append(f"{prefix}.threshold must be a number")

        weights = tier_0.get("priority_weights")
        if not isinstance(weights, dict):
            errors.append("tier_0.priority_weights must be a mapping")
        else:
            for group in _PRIORITY_GROUPS:
                if group not in weights:
                    errors.append(f"tier_0.priority_weights missing {group!r}")
                elif not _is_number(weights[group]):
                    errors.append(
                        f"tier_0.priority_weights[{group!r}] must be a number"
                    )

    def _validate_setpoints(
        self, errors: list[str], tier_1: dict[str, Any]
    ) -> None:
        """Проверяет полосы сетпоинтов: числа и ``min <= max``."""
        setpoints = tier_1.get("setpoints")
        if not isinstance(setpoints, dict) or not setpoints:
            errors.append("tier_1.setpoints must be a non-empty mapping")
            return

        for name, entry in setpoints.items():
            prefix = f"tier_1.setpoints.{name}"
            if not isinstance(entry, dict):
                errors.append(f"{prefix} must be a mapping")
                continue
            low = _number_or_none(entry.get("min"))
            high = _number_or_none(entry.get("max"))
            if low is None or high is None:
                errors.append(f"{prefix} must contain numeric min and max")
                continue
            if low > high:
                errors.append(f"{prefix} has min > max ({low} > {high})")

    def _validate_gain_bounds(
        self, errors: list[str], tier_1: dict[str, Any]
    ) -> None:
        """Проверяет, что gain'ов ровно семь и у каждого корректный bounds."""
        bounds = tier_1.get("gain_bounds")
        if not isinstance(bounds, dict):
            errors.append("tier_1.gain_bounds must be a mapping")
            return

        expected = set(GainVector.field_names())
        actual = set(bounds)
        if actual != expected:
            errors.append(
                "tier_1.gain_bounds must contain exactly "
                f"{len(expected)} gains; missing={sorted(expected - actual)}, "
                f"extra={sorted(actual - expected)}"
            )

        for name, entry in bounds.items():
            prefix = f"tier_1.gain_bounds.{name}"
            if not isinstance(entry, dict):
                errors.append(f"{prefix} must be a mapping")
                continue
            low = _number_or_none(entry.get("min"))
            high = _number_or_none(entry.get("max"))
            init = _number_or_none(entry.get("init"))
            tau = _number_or_none(entry.get("tau"))
            if low is None or high is None or init is None or tau is None:
                errors.append(f"{prefix} must contain numeric min/max/init/tau")
                continue
            if low > high:
                errors.append(f"{prefix} has min > max ({low} > {high})")
            if not (low <= init <= high):
                errors.append(f"{prefix} init {init} is outside [{low}, {high}]")
            if tau <= 0:
                errors.append(f"{prefix} tau must be positive")

    def _validate_knees(
        self, errors: list[str], tier_1: dict[str, Any]
    ) -> None:
        """Проверяет threat_knee ∈ (0,1) и его равенство viability.knee."""
        coefficients = tier_1.get("gain_coefficients")
        if not isinstance(coefficients, dict):
            errors.append("tier_1.gain_coefficients must be a mapping")
            coefficients = {}

        threat = coefficients.get("threat_gain")
        if not isinstance(threat, dict):
            errors.append(
                "tier_1.gain_coefficients.threat_gain must be a mapping"
            )
            threat = {}

        knee = _number_or_none(threat.get("threat_knee"))
        if knee is None or not (0.0 < knee < 1.0):
            errors.append(
                "tier_1.gain_coefficients.threat_gain.threat_knee "
                "must be strictly in (0, 1)"
            )

        viability = tier_1.get("viability")
        if not isinstance(viability, dict):
            errors.append("tier_1.viability must be a mapping")
            return

        viability_knee = _number_or_none(viability.get("knee"))
        if viability_knee is None:
            errors.append("tier_1.viability.knee must be a number")
            return
        if knee is not None and abs(knee - viability_knee) > 1e-9:
            errors.append(
                "tier_1.viability.knee must equal "
                "tier_1.gain_coefficients.threat_gain.threat_knee "
                f"({viability_knee} != {knee})"
            )

    def _validate_simple_sections(
        self, errors: list[str], tier_1: dict[str, Any]
    ) -> None:
        """Проверяет, что основные секции Tier 1 существуют и являются словарями."""
        for section in ("valence", "modes", "controller", "trust", "layers", "fallback"):
            if not isinstance(tier_1.get(section), dict):
                errors.append(f"tier_1.{section} must be a mapping")

        # Хронический привод §6: порог "одна переменная вне полосы N тиков" > 0.
        modes = tier_1.get("modes")
        if isinstance(modes, dict):
            unresolved = _number_or_none(modes.get("exploration_unresolved_ticks"))
            if unresolved is None or unresolved <= 0:
                errors.append(
                    "tier_1.modes.exploration_unresolved_ticks must be positive"
                )

    def _validate_controller(
        self, errors: list[str], tier_1: dict[str, Any]
    ) -> None:
        """Проверяет секцию контроллера: λ_pe ∈ [0, 5] (§8.2, 0.9b).

        Верхняя граница — защита от опечатки (0.5 vs 5.0 легко перепутать):
        при λ_pe > 5 член −λ_pe·PE_world доминировал бы над F (0.1–4.0) и
        система всегда выбирала бы call_model/call_internet при PE_world > 0.
        Это не искусственное сужение, а явная граница разумного pull к
        проверке мира.
        """
        controller = tier_1.get("controller")
        if not isinstance(controller, dict):
            errors.append("tier_1.controller must be a mapping")
            return

        lambda_pe = _number_or_none(controller.get("lambda_pe"))
        if lambda_pe is None or not (0.0 <= lambda_pe <= 5.0):
            errors.append("tier_1.controller.lambda_pe must be in [0, 5]")

    def _validate_trust(
        self, errors: list[str], tier_1: dict[str, Any]
    ) -> None:
        """Проверяет веса доверия: beta/theta/initial/pe_epsilon (§8.5)."""
        trust = tier_1.get("trust")
        if not isinstance(trust, dict):
            errors.append("tier_1.trust must be a mapping")
            return

        beta = _number_or_none(trust.get("beta_weight"))
        if beta is None or not (0.0 < beta <= 1.0):
            errors.append("tier_1.trust.beta_weight must be in (0, 1]")

        theta = _number_or_none(trust.get("theta_min"))
        if theta is None or not (0.0 <= theta <= 1.0):
            errors.append("tier_1.trust.theta_min must be in [0, 1]")

        for key in ("initial_user", "initial_internet", "initial_model", "initial_self_probe"):
            value = _number_or_none(trust.get(key))
            if value is None or not (0.0 <= value <= 1.0):
                errors.append(f"tier_1.trust.{key} must be in [0, 1]")

        epsilon = _number_or_none(trust.get("pe_epsilon"))
        if epsilon is None or epsilon <= 0.0:
            errors.append("tier_1.trust.pe_epsilon must be positive")

    def _validate_fallback(
        self, errors: list[str], tier_1: dict[str, Any]
    ) -> None:
        """Проверяет fallback: безопасные действия и пороги (бюджет, сепарация)."""
        fallback = tier_1.get("fallback")
        if not isinstance(fallback, dict):
            errors.append("tier_1.fallback must be a mapping")
            return

        actions = fallback.get("safe_actions")
        if not isinstance(actions, list) or not actions:
            errors.append("tier_1.fallback.safe_actions must be a non-empty list")
        else:
            valid = {action.value for action in ACTIVE_ACTIONS}
            for name in actions:
                if name not in valid:
                    errors.append(
                        f"tier_1.fallback.safe_actions has unknown action {name!r}"
                    )

        budget = _number_or_none(fallback.get("budget_panic_threshold"))
        if budget is None or not (0.0 < budget < 1.0):
            errors.append(
                "tier_1.fallback.budget_panic_threshold must be in (0, 1)"
            )

        separation = _number_or_none(fallback.get("separation_repair_threshold"))
        if separation is None or not (0.0 < separation < 1.0):
            errors.append(
                "tier_1.fallback.separation_repair_threshold must be in (0, 1)"
            )

    def _validate_endogenous(
        self, errors: list[str], tier_1: dict[str, Any]
    ) -> None:
        """Проверяет параметры сна, включая четыре триггера (§8.8).

        Триггеры валидируются по смыслу, а не только на наличие:
        ``0 < sleep_pressure_trigger < micro_sleep_pressure_trigger < 1``
        (full sleep обязан наступать раньше micro-форса), интервал и дельта
        положительны. Иначе легко получить «сон, который никогда не
        срабатывает» или «micro раньше full» и не заметить этого.
        """
        endogenous = tier_1.get("endogenous")
        if not isinstance(endogenous, dict):
            errors.append("tier_1.endogenous must be a mapping")
            return

        for key in _REQUIRED_ENDOGENOUS:
            if key not in endogenous:
                errors.append(f"tier_1.endogenous missing {key!r}")

        saturation = _number_or_none(endogenous.get("f_saturation"))
        if "f_saturation" in endogenous and (
            saturation is None or saturation <= 0
        ):
            errors.append("tier_1.endogenous.f_saturation must be positive")

        full_trigger = _number_or_none(endogenous.get("sleep_pressure_trigger"))
        micro_trigger = _number_or_none(
            endogenous.get("micro_sleep_pressure_trigger")
        )
        if full_trigger is not None and not (0.0 < full_trigger < 1.0):
            errors.append(
                "tier_1.endogenous.sleep_pressure_trigger must be in (0, 1)"
            )
        if micro_trigger is not None and not (0.0 < micro_trigger < 1.0):
            errors.append(
                "tier_1.endogenous.micro_sleep_pressure_trigger must be in (0, 1)"
            )
        if (
            full_trigger is not None
            and micro_trigger is not None
            and full_trigger >= micro_trigger
        ):
            errors.append(
                "tier_1.endogenous.sleep_pressure_trigger must be < "
                "micro_sleep_pressure_trigger"
            )

        interval = _number_or_none(endogenous.get("micro_sleep_interval_ticks"))
        if interval is not None and interval <= 0:
            errors.append(
                "tier_1.endogenous.micro_sleep_interval_ticks must be positive"
            )

        force_delta = _number_or_none(endogenous.get("micro_sleep_force_delta"))
        if force_delta is not None and force_delta <= 0:
            errors.append(
                "tier_1.endogenous.micro_sleep_force_delta must be positive"
            )

    def _validate_yoked(
        self, errors: list[str], tier_1: dict[str, Any]
    ) -> None:
        """Проверяет параметры yoked-контроля: seeds и долю ratio_target."""
        yoked = tier_1.get("yoked")
        if not isinstance(yoked, dict):
            errors.append("tier_1.yoked must be a mapping")
            return

        seeds = yoked.get("seeds")
        if not isinstance(seeds, list) or not seeds:
            errors.append("tier_1.yoked.seeds must be a non-empty list")

        ratio = _number_or_none(yoked.get("ratio_target"))
        if ratio is None or not (0.0 < ratio < 1.0):
            errors.append("tier_1.yoked.ratio_target must be strictly in (0, 1)")

        resamples = _number_or_none(yoked.get("bootstrap_resamples"))
        if resamples is None or resamples <= 0:
            errors.append("tier_1.yoked.bootstrap_resamples must be positive")

        alpha = _number_or_none(yoked.get("alpha"))
        if alpha is None or not (0.0 < alpha < 1.0):
            errors.append("tier_1.yoked.alpha must be strictly in (0, 1)")

    def _validate_predictive_goals(
        self, errors: list[str], tier_1: dict[str, Any]
    ) -> None:
        """Проверяет цели: непустой список и внешний референт у каждой."""
        goals = tier_1.get("predictive_goals")
        if not isinstance(goals, list) or not goals:
            errors.append("tier_1.predictive_goals must be a non-empty list")
            return

        for index, goal in enumerate(goals):
            prefix = f"tier_1.predictive_goals[{index}]"
            if not isinstance(goal, dict):
                errors.append(f"{prefix} must be a mapping")
                continue
            for key in ("name", "target_variable", "referent", "note"):
                if key not in goal:
                    errors.append(f"{prefix} missing {key!r}")
            referent = goal.get("referent")
            if not isinstance(referent, str) or not referent.strip():
                errors.append(f"{prefix}.referent must be a non-empty string")
            elif referent not in _REFERENTS:
                errors.append(f"{prefix}.referent {referent!r} is not allowed")

    def _validate_prediction_error(
        self, errors: list[str], tier_1: dict[str, Any]
    ) -> None:
        """Проверяет три параметра раздельных каналов PE (§0.8)."""
        pe = tier_1.get("prediction_error")
        if not isinstance(pe, dict):
            errors.append("tier_1.prediction_error must be a mapping")
            return

        for key in (
            "pe_user_smoothing",
            "pe_world_smoothing",
            "pe_calibration_window",
        ):
            if key not in pe:
                errors.append(f"tier_1.prediction_error missing {key!r}")

        for key in ("pe_user_smoothing", "pe_world_smoothing"):
            value = _number_or_none(pe.get(key))
            if key in pe and (value is None or not (0.0 < value <= 1.0)):
                errors.append(f"tier_1.prediction_error.{key} must be in (0, 1]")

        window = _number_or_none(pe.get("pe_calibration_window"))
        if "pe_calibration_window" in pe and (
            window is None or window <= 0
        ):
            errors.append(
                "tier_1.prediction_error.pe_calibration_window must be positive"
            )

    def _validate_phase_gate(
        self, errors: list[str], tier_1: dict[str, Any]
    ) -> None:
        """Проверяет необязательную карту фазовой маркировки ``tier_1.phase_gate``.

        ``phase_gate`` — гибридный маркер: {полный_путь_к_листу: фаза}. Отсутствие
        секции допустимо (все параметры активны на Фазе 0). Если секция есть:
        ключи — непустые строки-пути, значения — целые >= 1 (фаза активации
        будущего параметра). Так геном остаётся полной конституцией, но тест
        «каждый параметр потребляется» проверяет только активные параметры.
        """
        gate = tier_1.get("phase_gate")
        if gate is None:
            return
        if not isinstance(gate, dict):
            errors.append("tier_1.phase_gate must be a mapping")
            return
        for path, phase in gate.items():
            if not isinstance(path, str) or not path:
                errors.append("tier_1.phase_gate keys must be non-empty strings")
                continue
            phase_num = _number_or_none(phase)
            if phase_num is None or int(phase_num) != phase_num or phase_num < 1:
                errors.append(
                    f"tier_1.phase_gate[{path!r}] must be an integer >= 1"
                )

    def _validate_tier_2(self, errors: list[str]) -> None:
        """Проверяет слоты Tier 2 и дефолты четырёх слотов репродукции."""
        tier_2 = self._data.get("tier_2")
        if not isinstance(tier_2, dict):
            errors.append("tier_2 section is missing or not a mapping")
            return

        items = tier_2.get("items")
        if not isinstance(items, list) or not items:
            errors.append("tier_2.items must be a non-empty list")
            return

        by_path: dict[str, dict[str, Any]] = {}
        for index, item in enumerate(items):
            prefix = f"tier_2.items[{index}]"
            if not isinstance(item, dict):
                errors.append(f"{prefix} must be a mapping")
                continue
            for key in ("path", "value", "available_from_phase"):
                if key not in item:
                    errors.append(f"{prefix} missing {key!r}")
            path = item.get("path")
            if isinstance(path, str):
                by_path[path] = item
            phase = item.get("available_from_phase")
            if "available_from_phase" in item and not _is_number(phase):
                errors.append(f"{prefix}.available_from_phase must be a number")

        for path, expected in _REPRODUCTION_DEFAULTS.items():
            item = by_path.get(path)
            if item is None:
                errors.append(f"tier_2.items missing reproduction slot {path!r}")
            elif item.get("value") != expected:
                errors.append(
                    f"tier_2.items {path!r} default must be {expected!r}, "
                    f"got {item.get('value')!r}"
                )

    def _validate_ontogeny(self, errors: list[str]) -> None:
        """Проверяет онтогенез: интернализацию, окна пластичности и llm_gate."""
        ontogeny = self._data.get("ontogeny")
        if not isinstance(ontogeny, dict):
            errors.append("ontogeny section is missing or not a mapping")
            return

        internalization = ontogeny.get("internalization")
        if not isinstance(internalization, dict):
            errors.append("ontogeny.internalization must be a mapping")
        else:
            for variable in ("sigma_user", "sigma_self", "sigma_world"):
                entry = internalization.get(variable)
                prefix = f"ontogeny.internalization.{variable}"
                if not isinstance(entry, dict):
                    errors.append(f"{prefix} must be a mapping")
                    continue
                for key in ("initial_support", "target_support", "eta"):
                    if key not in entry:
                        errors.append(f"{prefix} missing {key!r}")
                eta = _number_or_none(entry.get("eta"))
                if "eta" in entry and (eta is None or eta <= 0):
                    errors.append(f"{prefix}.eta must be positive")

        windows = ontogeny.get("plasticity_windows")
        if not isinstance(windows, dict) or not windows:
            errors.append("ontogeny.plasticity_windows must be a non-empty mapping")
        else:
            for name, entry in windows.items():
                prefix = f"ontogeny.plasticity_windows.{name}"
                if not isinstance(entry, dict):
                    errors.append(f"{prefix} must be a mapping")
                    continue
                open_tick = _number_or_none(entry.get("open"))
                close_raw = entry.get("close")
                rate = _number_or_none(entry.get("rate_multiplier"))
                if open_tick is None:
                    errors.append(f"{prefix}.open must be a number")
                if close_raw is not None:
                    close_tick = _number_or_none(close_raw)
                    if close_tick is None:
                        errors.append(f"{prefix}.close must be a number or null")
                    elif open_tick is not None and close_tick < open_tick:
                        errors.append(f"{prefix}.close must be >= open")
                if rate is None or rate <= 0:
                    errors.append(f"{prefix}.rate_multiplier must be positive")

        llm_gate = ontogeny.get("llm_gate")
        if not isinstance(llm_gate, dict):
            errors.append("ontogeny.llm_gate must be a mapping")
        else:
            if "narrative_allowed_from_tick" not in llm_gate:
                errors.append(
                    "ontogeny.llm_gate missing 'narrative_allowed_from_tick'"
                )
            if not isinstance(llm_gate.get("forbid_first_person_before"), bool):
                errors.append(
                    "ontogeny.llm_gate.forbid_first_person_before "
                    "must be a boolean"
                )
            source = llm_gate.get("self_report_source")
            if not isinstance(source, str) or not source.strip():
                errors.append(
                    "ontogeny.llm_gate.self_report_source "
                    "must be a non-empty string"
                )

    # ------------------------------------------------------------------
    # Чтение: Tier 0 и gains
    # ------------------------------------------------------------------
    def _tier_1(self) -> dict[str, Any]:
        """Возвращает секцию tier_1 или ConfigError, если её нет."""
        return _as_mapping(self._data.get("tier_1"), "tier_1")

    def _tier_1_section(self, name: str) -> dict[str, Any]:
        """Возвращает deepcopy секции tier_1.<name>."""
        return copy.deepcopy(
            _as_mapping(self._tier_1().get(name), f"tier_1.{name}")
        )

    def get_setpoint(self, name: str) -> SetpointSpec:
        """Возвращает полосу сетпоинта по имени."""
        self.ensure_loaded()
        setpoints = _as_mapping(self._tier_1().get("setpoints"), "tier_1.setpoints")
        entry = _as_mapping(setpoints.get(name), f"tier_1.setpoints.{name}")
        try:
            return SetpointSpec(
                name=name,
                min_val=float(entry["min"]),
                max_val=float(entry["max"]),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ConfigError(f"invalid setpoint {name!r}") from exc

    def get_setpoints(self) -> list[SetpointSpec]:
        """Возвращает все полосы сетпоинтов как список ``SetpointSpec``.

        Список нужен свободной функции ``band_errors`` (invariants.py): и
        GainSystem, и ModeSystem считают ``E_band = sum(ρ_i)`` по всем
        сетпоинтам из одного источника. Порядок повторяет порядок секции
        ``tier_1.setpoints`` в YAML.
        """
        self.ensure_loaded()
        setpoints = _as_mapping(
            self._tier_1().get("setpoints"), "tier_1.setpoints"
        )
        specs: list[SetpointSpec] = []
        for name, entry in setpoints.items():
            mapping = _as_mapping(entry, f"tier_1.setpoints.{name}")
            try:
                specs.append(
                    SetpointSpec(
                        name=str(name),
                        min_val=float(mapping["min"]),
                        max_val=float(mapping["max"]),
                    )
                )
            except (KeyError, TypeError, ValueError) as exc:
                raise ConfigError(f"invalid setpoint {name!r}") from exc
        return specs

    def get_invariants(self) -> list[InvariantSpec]:
        """Возвращает список спецификаций инвариантов Tier 0."""
        self.ensure_loaded()
        tier_0 = _as_mapping(self._data.get("tier_0"), "tier_0")
        raw = tier_0.get("invariants")
        if not isinstance(raw, list):
            raise ConfigError("tier_0.invariants must be a list")
        specs: list[InvariantSpec] = []
        for index, item in enumerate(raw):
            entry = _as_mapping(item, f"tier_0.invariants[{index}]")
            try:
                specs.append(
                    InvariantSpec(
                        name=str(entry["name"]),
                        param=str(entry["param"]),
                        operator=str(entry["operator"]),
                        threshold=float(entry["threshold"]),
                        message=str(entry["message"]),
                    )
                )
            except KeyError as exc:
                raise ConfigError(
                    f"tier_0.invariants[{index}] is incomplete"
                ) from exc
        return specs

    def check_invariants(self, h: StateVector) -> list[str]:
        """Возвращает нарушения Tier 0 для конкретного вектора состояния."""
        self.ensure_loaded()
        return check_all(h, self.get_invariants())

    def get_priority_weight(self, group: str) -> float:
        """Возвращает вес группы приоритетов Tier 0."""
        self.ensure_loaded()
        tier_0 = _as_mapping(self._data.get("tier_0"), "tier_0")
        weights = _as_mapping(
            tier_0.get("priority_weights"), "tier_0.priority_weights"
        )
        if group not in weights:
            raise ConfigError(f"unknown priority group {group!r}")
        return float(weights[group])

    def get_gain_specs(self) -> dict[str, GainSpec]:
        """Возвращает все GainSpec, собранные из tier_1.gain_bounds."""
        self.ensure_loaded()
        bounds = _as_mapping(
            self._tier_1().get("gain_bounds"), "tier_1.gain_bounds"
        )
        return {
            name: self._build_gain_spec(name, entry)
            for name, entry in bounds.items()
        }

    def get_gain_spec(self, name: str) -> GainSpec:
        """Возвращает GainSpec одного параметра из tier_1.gain_bounds."""
        self.ensure_loaded()
        bounds = _as_mapping(
            self._tier_1().get("gain_bounds"), "tier_1.gain_bounds"
        )
        if name not in bounds:
            raise ConfigError(f"unknown gain {name!r}")
        return self._build_gain_spec(name, bounds[name])

    def _build_gain_spec(self, name: str, entry: Any) -> GainSpec:
        """Собирает GainSpec из словаря min/max/init/tau."""
        mapping = _as_mapping(entry, f"tier_1.gain_bounds.{name}")
        try:
            return GainSpec(
                name=name,
                min_val=float(mapping["min"]),
                max_val=float(mapping["max"]),
                init=float(mapping["init"]),
                tau=float(mapping["tau"]),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ConfigError(f"invalid gain bounds for {name!r}") from exc

    def get_gain_coefficients(self, name: str) -> dict[str, Any]:
        """Возвращает deepcopy коэффициентов из tier_1.gain_coefficients.

        Это отдельная секция YAML, не путать с ``get_gain_spec``: там
        границы и tau из ``gain_bounds``, а здесь формулы a1/e2/threat_knee.
        """
        self.ensure_loaded()
        coefficients = _as_mapping(
            self._tier_1().get("gain_coefficients"), "tier_1.gain_coefficients"
        )
        if name not in coefficients:
            raise ConfigError(f"unknown gain coefficients {name!r}")
        return copy.deepcopy(
            _as_mapping(
                coefficients[name], f"tier_1.gain_coefficients.{name}"
            )
        )

    # ------------------------------------------------------------------
    # Чтение: секции Tier 1
    # ------------------------------------------------------------------
    def get_viability_params(self) -> dict[str, Any]:
        """Возвращает параметры viability (knee, danger_norm, ...)."""
        self.ensure_loaded()
        return self._tier_1_section("viability")

    def get_valence_params(self) -> dict[str, Any]:
        """Возвращает коэффициенты валентности (§5)."""
        self.ensure_loaded()
        return self._tier_1_section("valence")

    def get_mode_params(self) -> dict[str, Any]:
        """Возвращает пороги переключения режимов (§6)."""
        self.ensure_loaded()
        return self._tier_1_section("modes")

    def get_controller_params(self) -> dict[str, Any]:
        """Возвращает параметры контроллера, включая частоту LLM (§0.7)."""
        self.ensure_loaded()
        return self._tier_1_section("controller")

    def get_trust_params(self) -> dict[str, Any]:
        """Возвращает параметры доверия к каналам (включая pe_epsilon, §8.5)."""
        self.ensure_loaded()
        return self._tier_1_section("trust")

    def get_fallback_params(self) -> dict[str, Any]:
        """Возвращает параметры безопасного fallback (safe_actions и пороги)."""
        self.ensure_loaded()
        return self._tier_1_section("fallback")

    def get_layer_params(self) -> dict[str, Any]:
        """Возвращает интервалы слоёв и множители fast-тиков."""
        self.ensure_loaded()
        return self._tier_1_section("layers")

    def get_endogenous_params(self) -> dict[str, Any]:
        """Возвращает параметры эндогенной активности и sleep_pressure (§8.8)."""
        self.ensure_loaded()
        return self._tier_1_section("endogenous")

    def get_yoked_params(self) -> dict[str, Any]:
        """Возвращает параметры yoked-контроля."""
        self.ensure_loaded()
        return self._tier_1_section("yoked")

    def get_predictive_goals(self) -> list[PredictiveGoal]:
        """Возвращает четыре предсказательные цели с внешними референтами."""
        self.ensure_loaded()
        raw = self._tier_1().get("predictive_goals")
        if not isinstance(raw, list):
            raise ConfigError("tier_1.predictive_goals must be a list")
        goals: list[PredictiveGoal] = []
        for index, item in enumerate(raw):
            entry = _as_mapping(item, f"tier_1.predictive_goals[{index}]")
            try:
                goals.append(
                    PredictiveGoal(
                        name=str(entry["name"]),
                        target_variable=str(entry["target_variable"]),
                        referent=str(entry["referent"]),
                        note=str(entry.get("note", "")),
                    )
                )
            except KeyError as exc:
                raise ConfigError(
                    f"tier_1.predictive_goals[{index}] is incomplete"
                ) from exc
        return goals

    def get_pe_params(self) -> dict[str, Any]:
        """Возвращает три параметра раздельных каналов PE (§0.8)."""
        self.ensure_loaded()
        return self._tier_1_section("prediction_error")

    def get_phase_gate(self) -> dict[str, int]:
        """Возвращает карту фазовой маркировки {путь_к_листу: фаза}.

        Пустая карта = все параметры активны на текущей фазе (Фаза 0).
        Параметры, перечисленные здесь со значением > текущей фазы, активируются
        позже и НЕ обязаны читаться runtime-кодом сейчас; тест
        ``test_genome_params_consumed`` проверяет потребление только для путей,
        отсутствующих в этой карте (или имеющих фазу <= CURRENT_PHASE).
        """
        self.ensure_loaded()
        tier_1 = _as_mapping(self._data.get("tier_1"), "tier_1")
        gate = tier_1.get("phase_gate")
        if gate is None:
            return {}
        mapping = _as_mapping(gate, "tier_1.phase_gate")
        return {str(path): int(phase) for path, phase in mapping.items()}

    # ------------------------------------------------------------------
    # Чтение: онтогенез и Tier 2
    # ------------------------------------------------------------------
    def get_internalization(self, variable: str) -> dict[str, Any]:
        """Возвращает параметры интернализации для sigma_user/self/world."""
        self.ensure_loaded()
        ontogeny = _as_mapping(self._data.get("ontogeny"), "ontogeny")
        mapping = _as_mapping(
            ontogeny.get("internalization"), "ontogeny.internalization"
        )
        if variable not in mapping:
            raise ConfigError(f"unknown internalization variable {variable!r}")
        return copy.deepcopy(
            _as_mapping(
                mapping[variable], f"ontogeny.internalization.{variable}"
            )
        )

    def get_plasticity_window(self, name: str) -> PlasticityWindow:
        """Возвращает окно пластичности; close_tick=None для открытых окон."""
        self.ensure_loaded()
        ontogeny = _as_mapping(self._data.get("ontogeny"), "ontogeny")
        windows = _as_mapping(
            ontogeny.get("plasticity_windows"), "ontogeny.plasticity_windows"
        )
        entry = _as_mapping(
            windows.get(name), f"ontogeny.plasticity_windows.{name}"
        )
        try:
            close_raw = entry.get("close")
            return PlasticityWindow(
                name=name,
                open_tick=int(entry["open"]),
                close_tick=None if close_raw is None else int(close_raw),
                rate_multiplier=float(entry["rate_multiplier"]),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ConfigError(f"invalid plasticity window {name!r}") from exc

    def get_llm_gate(self) -> dict[str, Any]:
        """Возвращает правила доступа LLM к нарративу (llm_gate)."""
        self.ensure_loaded()
        ontogeny = _as_mapping(self._data.get("ontogeny"), "ontogeny")
        return copy.deepcopy(
            _as_mapping(ontogeny.get("llm_gate"), "ontogeny.llm_gate")
        )

    def get_tier2_items(self) -> list[dict[str, Any]]:
        """Возвращает deepcopy списка слотов Tier 2."""
        self.ensure_loaded()
        tier_2 = _as_mapping(self._data.get("tier_2"), "tier_2")
        items = tier_2.get("items")
        if not isinstance(items, list):
            raise ConfigError("tier_2.items must be a list")
        return copy.deepcopy(items)

    # ------------------------------------------------------------------
    # Экспорт (Фаза 0.10c: export_genome фасада)
    # ------------------------------------------------------------------
    def export(self) -> dict[str, Any]:
        """Возвращает полную копию загруженного генома как обычный словарь.

        Это deepcopy внутреннего словаря: вызывающий код получает независимый
        снимок, пригодный для JSON/YAML-сериализации и для протокола
        репродукции (Фаза 3). Сам реестр остаётся read-only: изменение
        возвращённого словаря не влияет на внутреннее состояние.
        """
        self.ensure_loaded()
        return copy.deepcopy(self._data)


__all__ = [
    "DEFAULT_GENOME_PATH",
    "GainSpec",
    "GenomeRegistry",
    "InvariantSpec",
    "PlasticityWindow",
    "PredictiveGoal",
    "SetpointSpec",
]
