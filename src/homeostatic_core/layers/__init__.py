"""
src/homeostatic_core/layers/__init__.py

Layer package of the homeostatic loop (phase 0.10b).

Public entry point for the three tick layers and their coordinator:

  * FastLayer         — real substrate interoception + viability shield (§0.6);
  * MediumLayer       — full consolidation tick (F, gains, valence, mode, sp, PE)
                        plus the sleep gate in medium ticks (§8.8);
  * SlowLayer         — reserved for slow maintenance tasks (sleep moved to medium);
  * LayerCoordinator  — fast/medium/slow threads over the state store.

The layer modules import ``state_store`` types only under ``TYPE_CHECKING`` and
talk to a duck-typed store, so importing this package does not pull psycopg.
"""

__version__ = "1.0.0"
__description__ = "Layer package: fast/medium/slow and their coordinator"

from .coordinator import LayerCoordinator
from .fast_layer import FastLayer
from .medium_layer import MediumLayer
from .slow_layer import SlowLayer

__all__ = [
    "FastLayer",
    "MediumLayer",
    "SlowLayer",
    "LayerCoordinator",
]
