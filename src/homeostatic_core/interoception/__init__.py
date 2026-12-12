"""
src/homeostatic_core/interoception/__init__.py

Interoception package: real substrate sensors, normalization and aggregation.

Public API: ``normalize`` (pure §9.2), ``InteroceptionManager`` (poll + aggregate
+ update h_t), and the driver registry types. The top-level homeostatic_core
facade intentionally does not import this package, so a bare ``import
homeostatic_core`` stays lightweight (types only).
"""

from .drivers import DRIVER_NAMES, DRIVERS, BaseDriver, SensorReading, build_default_drivers
from .manager import INTERO_FIELDS, InteroceptionManager, InteroceptionSnapshot
from .normalizer import normalize

__version__ = "1.0.0"
__description__ = "Interoception: sensors, normalization, aggregation"

__all__ = [
    "DRIVER_NAMES",
    "DRIVERS",
    "INTERO_FIELDS",
    "BaseDriver",
    "InteroceptionManager",
    "InteroceptionSnapshot",
    "SensorReading",
    "build_default_drivers",
    "normalize",
]

