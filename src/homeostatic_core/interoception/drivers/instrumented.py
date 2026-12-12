"""
src/homeostatic_core/interoception/drivers/instrumented.py

Instrumented model latency (intero_model_latency) measured by the LLM bridge.

There is no LLM on Phase 0, so the source (llm_bridge) is not available and the
driver returns (None, "missing") → hold_last 0.0. When the LLM is deployed the
bridge will push real latency samples here (Phase 2+).
"""

import logging
from typing import Any

from .base import BaseDriver, SensorReading

__version__ = "1.0.0"
__description__ = "Instrumented LLM latency driver (missing on 0.6b)"

# Логгер для модуля
logger = logging.getLogger(__name__)


class InstrumentedDriver(BaseDriver):
    """Инструментированный замер LLM. На 0.6b источника нет → missing."""

    name = "instrumented"

    def read(self, sensor: dict[str, Any]) -> SensorReading:
        return SensorReading(
            None, "missing", f"source {sensor.get('source')!r} not available on 0.6b"
        )
