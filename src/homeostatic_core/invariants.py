"""
src/homeostatic_core/invariants.py

Eval-free checking of Tier 0 invariants.

The module provides three free functions. ``check_all`` returns
human-readable violations for a concrete state vector, ``is_viable`` answers
whether the vector passes every invariant, and ``band_errors`` returns the
squared distance of each setpoint to its homeostatic band. Operators are
looked up in a fixed dictionary, so an invariant entry can never execute
arbitrary code: no ``eval``, ``exec``, ``compile`` or ``__import__`` is used.

``band_errors`` is the single source of truth for the setpoint band term
rho_i(h_i): both the gain layer (phase 0.7) and the rule controller
(phase 0.9) call it, so the two components can never drift apart.

The specifications themselves live in ``genome_registry.py``
(``InvariantSpec``, ``SetpointSpec``); this module only applies them, which
keeps the import graph acyclic: ``genome_registry`` imports ``invariants``,
never the reverse.
"""

__version__ = "1.1.0"
__description__ = "Eval-free invariant checks and setpoint band errors"

import logging
import operator
from typing import TYPE_CHECKING, Iterable

from homeostatic_core.errors import ConfigError

if TYPE_CHECKING:  # Импорт только для подсказок типов, без цикла в рантайме.
    from homeostatic_core.genome_registry import InvariantSpec, SetpointSpec
    from homeostatic_core.types import StateVector


# Логгер для этого модуля
logger = logging.getLogger(__name__)


# Фиксированный словарь операторов сравнения.
# Никакая строка из YAML не превращается в исполняемый код: имя оператора
# ищется здесь, а не передаётся в eval/exec.
_OPS = {
    ">=": operator.ge,
    "<=": operator.le,
    ">": operator.gt,
    "<": operator.lt,
    "==": operator.eq,
}


def check_all(h: "StateVector", specs: Iterable["InvariantSpec"]) -> list[str]:
    """Возвращает список нарушений инвариантов для вектора состояния ``h``.

    Для каждой спецификации вызывается ``spec.check(h)``. Если проверка
    вернула False, в результат попадает ``spec.message`` — заранее заданное
    человекочитаемое описание нарушения из генома. Пустой список означает,
    что все инварианты выполнены.

    Функция не глотает ошибки конфигурации: неизвестный оператор или поле
    внутри ``spec.check`` приводят к ``ConfigError``, потому что это дефект
    генома, а не допустимое состояние контура.
    """
    violations: list[str] = []
    for spec in specs:
        if not spec.check(h):
            violations.append(spec.message)

    if violations:
        logger.debug("Tier 0 invariant violations: %s", violations)
    return violations


def is_viable(h: "StateVector", specs: Iterable["InvariantSpec"]) -> bool:
    """True, если вектор состояния проходит все инварианты Tier 0.

    Это просто отрицание ``check_all``: удобная булева форма для щита
    жизнеспособности и других мест, где нужен только факт «жив/не жив»,
    без списка конкретных сообщений.
    """
    return not check_all(h, specs)


def band_errors(
    h: "StateVector", setpoints: Iterable["SetpointSpec"]
) -> dict[str, float]:
    """Возвращает {имя_сетпоинта: ρ_i(h_i)} — квадрат расстояния до полосы.

    Для каждого сетпоинта отклонение считается по §8.1:
    - внутри полосы [min, max] → 0;
    - ниже минимума → (min − h)²;
    - выше максимума → (h − max)².

    Сумма этих значений — это ``band_error`` (E_band) из §4.2: суммарное
    отклонение системы ото всех полос сразу. Функцию используют и GainSystem
    (0.7, для exploration_gain), и ModeSystem (0.7, для выбора EXPLORATION),
    и RuleController (0.9, для compute_F). Одна точка правды, чтобы формулы
    не разъехались (принцип «эвристика переходов — один объект»).

    Сетпоинт с именем, которого нет в StateVector, — ошибка конфигурации
    (``ConfigError``), а не тихий ноль: опечатка в геноме должна быть громкой.
    """
    errors: dict[str, float] = {}
    for spec in setpoints:
        try:
            value = float(getattr(h, spec.name))
        except AttributeError as exc:
            raise ConfigError(
                f"unknown StateVector field {spec.name!r} in setpoint band"
            ) from exc
        if value < spec.min_val:
            rho = (spec.min_val - value) ** 2
        elif value > spec.max_val:
            rho = (value - spec.max_val) ** 2
        else:
            rho = 0.0
        errors[spec.name] = rho
    return errors


__all__ = ["band_errors", "check_all", "is_viable"]
