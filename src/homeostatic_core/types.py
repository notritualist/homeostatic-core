"""
src/homeostatic_core/types.py

Core data types of the homeostatic loop.

This module defines the shared vocabulary used by every component:
discrete actions, modes, genome tiers, the state vector h_t, the gain
vector g_t, valence, separate prediction-error channels, controller
actions, training triplets, shield results and sleep reports.
The module contains data definitions only: no free-energy maths,
no gain updates, no sensor or database access.
"""

import json
import math
from dataclasses import dataclass, field, fields
from enum import Enum
from typing import Any, ClassVar, Optional

__version__ = "1.0.0"
__description__ = "Core data types and value objects"


class Action(str, Enum):
    """Действия, которые контур может выполнить или зарезервировать.

    Значения — строки, поэтому действие без потерь записывается
    в текстовые колонки БД. ``REFUSE`` зарезервирован: его выдаёт
    только щит жизнеспособности (viability_shield), контроллер
    не имеет права его выбирать.
    """

    WAIT = "wait"
    QUERY_USER = "query_user"
    SELF_PROBE = "self_probe"
    SAFE_PROBE = "safe_probe"
    CALL_MODEL = "call_model"
    CALL_INTERNET = "call_internet"
    REFUSE = "refuse"


# Действия, из которых контроллер может выбирать (§6).
ACTIVE_ACTIONS: frozenset[Action] = frozenset({
    Action.WAIT,
    Action.QUERY_USER,
    Action.SELF_PROBE,
    Action.SAFE_PROBE,
    Action.CALL_MODEL,
    Action.CALL_INTERNET,
})

# Действия, которые разрешено выдавать только защитному контуру (§6).
RESERVED_ACTIONS: frozenset[Action] = frozenset({Action.REFUSE})


class Mode(str, Enum):
    """Дискретные режимы контура (§6).

    PROTECTION — защита при высокой угрозе или нарушении Tier 0.
    EXPLORATION — исследование при заметной ошибке полосы.
    STABILITY — спокойное удержание состояния.
    """

    PROTECTION = "protection"
    EXPLORATION = "exploration"
    STABILITY = "stability"


class ValenceLabel(str, Enum):
    """Текстовая метка валентности события (§5)."""

    POSITIVE = "positive"
    NEUTRAL = "neutral"
    NEGATIVE = "negative"


class GenomeTier(Enum):
    """Уровни изменяемости параметров генома (§10.2).

    TIER_0 — инварианты, не меняются никогда;
    TIER_1 — параметры, меняющиеся только через протокол;
    TIER_2 — свободно настраиваемые параметры.
    Значения — целые числа, чтобы без преобразований ложиться
    в колонку ``tier SMALLINT`` таблицы генома.
    """

    TIER_0 = 0
    TIER_1 = 1
    TIER_2 = 2


@dataclass
class StateVector:
    """Вектор состояния h_t (группы A–E из §3).

    Все поля — float. Группа A — реальная интероцепция тела,
    группы B–E — ресурсы, эпистемические величины, ко-регуляция
    и проприоцепция. Производные величины (F_t, валентность, режим)
    и ошибки предсказания pe_user/pe_world в h_t не входят:
    они пишутся в лог отдельными полями.

    Все накопительные поля (sleep_pressure, F_t, valence, gains)
    обновляются на MEDIUM tick (2000 ms). Fast tick пишет только
    intero_* и viability_margin.
    """

    # --- Группа A: интероцепция (13 полей, все по умолчанию 0.0). ---
    intero_cpu_temp: float = 0.0
    intero_gpu_temp: float = 0.0
    intero_cpu_load: float = 0.0
    intero_gpu_load: float = 0.0
    intero_gpu_mem: float = 0.0
    intero_ram_pressure: float = 0.0
    intero_disk_space: float = 0.0
    intero_disk_io: float = 0.0
    intero_power_draw: float = 0.0
    intero_net_latency: float = 0.0
    intero_model_latency: float = 0.0
    intero_storage_risk: float = 0.0
    intero_restart_pressure: float = 0.0

    # --- Группа B: ресурсные. ---
    budget_margin: float = 1.0
    sleep_pressure: float = 0.0
    viability_margin: float = 1.0

    # --- Группа C: эпистемические. ---
    sigma_self: float = 0.8
    sigma_user: float = 0.9
    sigma_world: float = 0.7
    # kappa_calibration стартует В ПОЛОСЕ (0.0): на Фазе 0 внешнего референта для
    # рассогласованности ещё нет, поэтому «предполагаем калибровку». Растёт только
    # при реальном |conf−acc| снаружи (Фаза 1, пишет CalibrationTracker). Прежний
    # дефолт 0.5 лежал вне полосы [0.00, 0.10] и держал постоянный пол F≈1.6 и
    # вечный EXPLORATION даже после того, как действия снижали sigma_*.
    kappa_calibration: float = 0.0
    chi_contradictions: float = 0.0
    sigma_meta: float = 1.0

    # --- Группа D: ко-регуляция. ---
    coreg_proximity: float = 1.0
    coreg_trust: float = 0.8
    coreg_separation: float = 0.0
    coreg_internalization: float = 0.0

    # --- Группа E: проприоцепция. ---
    proprio_ownership_error: float = 0.0
    proprio_agency_confidence: float = 0.5

    # Явные списки полей по группам A–E из §3.
    # ClassVar не считается полем dataclass и не попадает в h_t.
    _GROUPS: ClassVar[dict[str, frozenset[str]]] = {
        "A": frozenset({
            "intero_cpu_temp",
            "intero_gpu_temp",
            "intero_cpu_load",
            "intero_gpu_load",
            "intero_gpu_mem",
            "intero_ram_pressure",
            "intero_disk_space",
            "intero_disk_io",
            "intero_power_draw",
            "intero_net_latency",
            "intero_model_latency",
            "intero_storage_risk",
            "intero_restart_pressure",
        }),
        "B": frozenset({"budget_margin", "sleep_pressure", "viability_margin"}),
        "C": frozenset({
            "sigma_self",
            "sigma_user",
            "sigma_world",
            "kappa_calibration",
            "chi_contradictions",
            "sigma_meta",
        }),
        "D": frozenset({
            "coreg_proximity",
            "coreg_trust",
            "coreg_separation",
            "coreg_internalization",
        }),
        "E": frozenset({"proprio_ownership_error", "proprio_agency_confidence"}),
    }

    @classmethod
    def field_names(cls) -> list[str]:
        """Возвращает имена всех полей в порядке объявления."""
        return [f.name for f in fields(cls)]

    @classmethod
    def group_of(cls, field_name: str) -> str:
        """Возвращает букву группы A–E, к которой относится поле.

        Если поля нет в векторе состояния, выбрасывается ValueError:
        молча игнорировать опечатку в имени поля нельзя.
        """
        for group, members in cls._GROUPS.items():
            if field_name in members:
                return group
        raise ValueError(f"Unknown StateVector field: {field_name!r}")

    def to_dict(self) -> dict[str, float]:
        """Преобразует вектор в обычный словарь {имя поля: значение}."""
        return {f.name: getattr(self, f.name) for f in fields(self)}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "StateVector":
        """Создаёт вектор из словаря.

        Лишние ключи (например, новые колонки из БД) игнорируются,
        значения приводятся к float. Так старая версия кода читает
        более новые записи без падения.
        """
        known = set(cls.field_names())
        return cls(**{name: float(value) for name, value in data.items() if name in known})

    def to_json(self) -> str:
        """Сериализует вектор в JSON-строку."""
        return json.dumps(self.to_dict(), ensure_ascii=False)

    @classmethod
    def from_json(cls, payload: str) -> "StateVector":
        """Восстанавливает вектор из JSON-строки."""
        return cls.from_dict(json.loads(payload))

    def to_list(self) -> list[float]:
        """Возвращает значения полей списком в порядке объявления."""
        return [getattr(self, name) for name in self.field_names()]

    @classmethod
    def from_list(cls, values: list[float]) -> "StateVector":
        """Создаёт вектор из списка значений в порядке объявления полей."""
        names = cls.field_names()
        if len(values) != len(names):
            raise ValueError(
                f"StateVector expects {len(names)} values, got {len(values)}"
            )
        return cls(**dict(zip(names, (float(value) for value in values))))

    def _combine(self, other: "StateVector", sign: float) -> "StateVector":
        """Поэлементно складывает или вычитает два вектора.

        sign = +1 для сложения, -1 для вычитания. Исходные векторы
        не изменяются: возвращается новый экземпляр.
        """
        if not isinstance(other, StateVector):
            raise TypeError("StateVector arithmetic requires another StateVector")
        return StateVector(**{
            name: getattr(self, name) + sign * getattr(other, name)
            for name in self.field_names()
        })

    def __add__(self, other: "StateVector") -> "StateVector":
        """Поэлементная сумма двух векторов состояния."""
        return self._combine(other, 1.0)

    def __sub__(self, other: "StateVector") -> "StateVector":
        """Поэлементная разность двух векторов состояния."""
        return self._combine(other, -1.0)

    def distance_to(self, other: "StateVector") -> float:
        """Евклидово расстояние между двумя векторами состояния."""
        return math.sqrt(
            sum(
                (left - right) ** 2
                for left, right in zip(self.to_list(), other.to_list())
            )
        )

    def clamp(self, bounds: dict[str, tuple[float, float]]) -> "StateVector":
        """Ограничивает поля заданными полосами и возвращает новый вектор.

        bounds — словарь {имя поля: (минимум, максимум)}. Поля,
        которых нет в bounds, остаются без изменений. Исходный
        вектор не мутируется.
        """
        values = self.to_dict()
        for name, (lower, upper) in bounds.items():
            if name in values:
                values[name] = min(max(values[name], lower), upper)
        return StateVector(**values)

    def max_intero(self) -> float:
        """Максимальное нормализованное значение среди полей группы A.

        Именно эта величина сравнивается с «коленом» в формуле
        threat_gain (§4.2): одно горячее или перегруженное
        измерение поднимает защитную нагрузку.
        """
        return max(getattr(self, name) for name in self._GROUPS["A"])


@dataclass
class GainVector:
    """Вектор из ровно семи усилений g_t (§4).

    Каждое поле — отдельный операционный параметр. Биологические
    аналоги указаны только в комментариях и не попадают
    в идентификаторы или строковые литералы (§0.4).
    """

    # Ожидаемая неопределённость — сенсорная точность (аналог ацетилхолина)
    sensory_precision: float = 1.0
    # Мотивация и готовность действовать (аналог дофамина)
    action_precision: float = 1.0
    # Бдительность, реакция на неожиданность (аналог норадреналина)
    arousal_gain: float = 0.2
    # Терпение, торможение переключений (аналог серотонина)
    inhibition_gain: float = 0.5
    # Тоническая защитная нагрузка (аналог кортизола)
    threat_gain: float = 0.0
    # Привязанность, вес доверенного канала (аналог окситоцина)
    affiliation_gain: float = 0.5
    # Вариативность, исследование, игра (аналог эндорфинов)
    exploration_gain: float = 0.1

    @classmethod
    def field_names(cls) -> list[str]:
        """Возвращает имена всех семи полей усилений в порядке объявления."""
        return [f.name for f in fields(cls)]

    def to_dict(self) -> dict[str, float]:
        """Преобразует усиления в обычный словарь {имя поля: значение}."""
        return {f.name: getattr(self, f.name) for f in fields(self)}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "GainVector":
        """Создаёт усиления из словаря, игнорируя лишние ключи."""
        known = set(cls.field_names())
        return cls(**{name: float(value) for name, value in data.items() if name in known})

    def clamp(self, bounds: dict[str, tuple[float, float]]) -> "GainVector":
        """Ограничивает усиления заданными полосами и возвращает новый вектор.

        bounds — словарь {имя поля: (минимум, максимум)}. Поля,
        которых нет в bounds, остаются без изменений. Исходный
        вектор не мутируется.
        """
        values = self.to_dict()
        for name, (lower, upper) in bounds.items():
            if name in values:
                values[name] = min(max(values[name], lower), upper)
        return GainVector(**values)


@dataclass
class Valence:
    """Валентность события: числовой скаляр и текстовая метка (§5)."""

    scalar: float
    label: ValenceLabel


@dataclass
class PredictionError:
    """Раздельные ошибки предсказания (§0.8).

    pe_user — ошибка предсказания поведения ко-регулятора,
    pe_world — ошибка предсказания среды, задачи или факта.
    Два канала нужны для раздельной калибровки и оценки доверия.
    """

    pe_user: float = 0.0
    pe_world: float = 0.0

    def to_dict(self) -> dict[str, float]:
        """Преобразует ошибки в словарь {имя поля: значение}."""
        return {"pe_user": self.pe_user, "pe_world": self.pe_world}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PredictionError":
        """Создаёт ошибки из словаря; отсутствующие каналы остаются нулевыми."""
        return cls(
            pe_user=float(data.get("pe_user", 0.0)),
            pe_world=float(data.get("pe_world", 0.0)),
        )


@dataclass
class CoreAction:
    """Действие, предложенное контроллером (§7).

    action_type — одно из действий Action; parameters — аргументы
    для исполнителя; confidence — уверенность выбора; reasoning —
    короткое обоснование; source — кто предложил действие
    (по умолчанию сам контроллер); was_explore — было ли действие
    выбрано веткой ε-исследования (нужно, чтобы флаг исследования
    не терялся внутри контроллера и попадал в журнал версий).
    """

    action_type: Action
    parameters: dict[str, Any]
    confidence: float
    reasoning: str
    source: str = "controller"
    # True для случайного ε-greedy выбора (чистое исследование, §4.3).
    was_explore: bool = False

    def to_dict(self) -> dict[str, Any]:
        """Преобразует действие в словарь, пригодный для лога."""
        return {
            "action_type": self.action_type.value,
            "parameters": dict(self.parameters),
            "confidence": self.confidence,
            "reasoning": self.reasoning,
            "source": self.source,
            "was_explore": self.was_explore,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CoreAction":
        """Восстанавливает действие из словаря, возвращая Action в action_type."""
        return cls(
            action_type=Action(data["action_type"]),
            parameters=dict(data.get("parameters") or {}),
            confidence=float(data.get("confidence", 0.0)),
            reasoning=str(data.get("reasoning", "")),
            source=str(data.get("source", "controller")),
            was_explore=bool(data.get("was_explore", False)),
        )


@dataclass
class Triplet:
    """Обучающая тройка h_t, действие, h_next (§10.3, таблица hc_training_log).

    Одна запись соответствует одному тику: состояние до действия,
    выбранное действие, состояние после, предсказание, свободная
    энергия до и после, валентность и признаки атрибуции. Ошибки
    предсказания хранятся раздельно в pe_user и pe_world (§0.8).
    """

    id: Optional[int]
    ts: str
    tick: int
    phase: str
    h_t: StateVector
    g_t: GainVector
    action: Action
    h_next: StateVector
    predicted_next: Optional[dict[str, Any]]
    F_before: float
    F_after: float
    valence: Valence
    ownership_error: float
    was_own_action: bool
    was_explore: bool
    pe_user: float
    pe_world: float
    session_id: Optional[str]
    context: Optional[dict[str, Any]]


@dataclass
class ShieldResult:
    """Результат проверки действия щитом жизнеспособности (§7).

    blocked — действие запрещено; violations — список нарушенных
    инвариантов; fallback_action — безопасная замена, если она есть.
    """

    blocked: bool
    violations: list[str] = field(default_factory=list)
    fallback_action: Optional[Action] = None


@dataclass
class SleepReport:
    """Отчёт одного цикла консолидации (full или micro sleep).

    Содержит режим, счётчики воспроизведений, twitches, прунинга
    и консолидаций, ошибки предиктора и self-model до/после,
    ошибку калибровки и давление сна до/после цикла.
    """

    mode: Mode = Mode.STABILITY
    replayed: int = 0
    twitches: int = 0
    pruned: int = 0
    consolidated: int = 0
    predictor_error_before: float = 0.0
    predictor_error_after: float = 0.0
    self_error_before: float = 0.0
    self_error_after: float = 0.0
    calibration_error: float = 0.0
    sleep_pressure_before: float = 0.0
    sleep_pressure_after: float = 0.0

    @classmethod
    def empty(cls) -> "SleepReport":
        """Возвращает пустой отчёт: режим STABILITY и все счётчики нулевые."""
        return cls()


__all__ = [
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
