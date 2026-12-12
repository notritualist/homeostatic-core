"""
src/homeostatic_core/invariants.py

Eval-free checking of Tier 0 invariants.

The module deliberately provides only two free functions. ``check_all``
returns human-readable violations for a concrete state vector, and
``is_viable`` answers whether the vector passes every invariant. Operators
are looked up in a fixed dictionary, so an invariant entry can never execute
arbitrary code: no ``eval``, ``exec``, ``compile`` or ``__import__`` is used.

The invariant specifications themselves live in ``genome_registry.py``
(``InvariantSpec``); this module only applies them, which keeps the import
graph acyclic: ``genome_registry`` imports ``invariants``, never the reverse.
"""

__version__ = "1.0.0"
__description__ = "Eval-free Tier 0 invariant checks"

import logging
import operator
from typing import TYPE_CHECKING, Iterable

if TYPE_CHECKING:  # Импорт только для подсказок типов, без цикла в рантайме.
    from homeostatic_core.genome_registry import InvariantSpec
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


__all__ = ["check_all", "is_viable"]
