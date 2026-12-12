"""
src/homeostatic_core/interoception/drivers/http_probe.py

Measures the latency to an LLM /health endpoint over HTTP.

On 0.6b the default config has ``endpoint: null`` (no LLM deployed yet), so the
driver returns (None, "missing") → hold_last 0.0. The live HTTP path exists (the
url will work once an endpoint is configured) but the live probe belongs to
Phase 2+ in terms of testing; there is no pytest that starts a real server.
"""

import logging
import time
import urllib.request
from typing import Any, Callable

from .base import BaseDriver, SensorReading

__version__ = "1.0.0"
__description__ = "HTTP latency probe driver (LLM health endpoint)"

# Логгер для модуля
logger = logging.getLogger(__name__)


class HttpProbeDriver(BaseDriver):
    """Меряет задержку до health-эндпоинта. endpoint=null → missing (hold_last)."""

    name = "http_probe"

    def __init__(
        self,
        urlopen: Callable[..., Any] = urllib.request.urlopen,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        self._urlopen = urlopen
        self._clock = clock

    def read(self, sensor: dict[str, Any]) -> SensorReading:
        endpoint = sensor.get("endpoint")
        if not endpoint:
            return SensorReading(None, "missing", "endpoint not configured (LLM not deployed)")
        timeout = float(sensor.get("timeout_s", 5))
        try:
            start = self._clock()
            with self._urlopen(endpoint, timeout=timeout) as resp:
                resp.read(1)
            return SensorReading(self._clock() - start, "ok", str(endpoint))
        except Exception as exc:  # noqa: BLE001 - любые сетевые ошибки
            return SensorReading(None, "error", f"http_probe: {exc}")
