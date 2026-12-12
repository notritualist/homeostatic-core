"""
src/homeostatic_core/interoception/normalizer.py

Normalization of raw sensor values into [0, 1+] per §9.2.

safe_max maps to norm 0.5, danger_max to norm 1.0, values beyond danger exceed
1.0 (a Tier 0 violation). This is the canonical implementation used by the
runtime manager and the monitor; the pre-flight check script keeps its own copy
because it must run standalone (before the package is installed).
"""

__version__ = "1.0.0"
__description__ = "Sensor value normalization (§9.2)"


def normalize(value: float, safe_max: float, danger_max: float) -> float:
    """Нормализует сырое значение по §9.2.

    0.0 — идеально; 0.5 — граница safe_max; 1.0 — граница danger_max; >1.0 — нарушение.
    Деление на ноль защищено: при safe_max=0 нижняя ветка даёт 0.0, при
    danger_max=0 значение выше danger трактуется как 1.0.
    """
    if value <= safe_max:
        return 0.5 * value / safe_max if safe_max else 0.0
    if value <= danger_max:
        if danger_max == safe_max:
            return 0.5
        return 0.5 + 0.5 * (value - safe_max) / (danger_max - safe_max)
    return 1.0 + (value - danger_max) / danger_max if danger_max else 1.0
