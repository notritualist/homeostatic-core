"""
src/homeostatic_core/__init__.py

Public entry point of the homeostatic-core package.
Exports the core version and the shared data types of the loop,
so callers can simply write ``from homeostatic_core import Action``.
"""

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
__all__ = [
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
