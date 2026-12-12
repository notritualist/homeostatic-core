"""
src/homeostatic_core/interoception/drivers/nvidia_smi.py

Reads GPU metrics via nvidia-smi (proprietary NVIDIA driver only).

Each field is queried with a separate ``nvidia-smi --query-gpu=<field>
--format=csv,noheader,nounits`` call, which returns one value per line
(e.g. "65\n"). A ``denominator_query`` (e.g. memory.total) turns the reading
into a ratio (memory.used / memory.total). ``shutil.which`` and
``subprocess.run`` are injectable so tests run without a real GPU.
"""

import logging
import shutil
import subprocess
from typing import Any, Callable, Optional

from .base import BaseDriver, SensorReading

__version__ = "1.0.0"
__description__ = "NVIDIA nvidia-smi GPU metrics driver"

# Логгер для модуля
logger = logging.getLogger(__name__)


class NvidiaSmiDriver(BaseDriver):
    """Читает поля GPU через nvidia-smi; поддерживает отношение (denominator)."""

    name = "nvidia_smi"

    def __init__(
        self,
        which: Callable[[str], Optional[str]] = shutil.which,
        run: Callable[..., Any] = subprocess.run,
    ) -> None:
        self._which = which
        self._run = run

    def _query(self, field: str) -> float:
        """Один запрос к nvidia-smi (первая GPU) → число.

        Бросает исключение, если бинарь недоступен, вернул ошибку или пустой вывод.
        """
        exe = self._which("nvidia-smi")
        if not exe:
            raise FileNotFoundError("nvidia-smi not found")
        out = self._run(
            [exe, f"--query-gpu={field}", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10, check=False,
        )
        if out.returncode != 0:
            raise RuntimeError((out.stderr or "nvidia-smi failed").strip())
        first = out.stdout.strip().splitlines()[0].strip()
        return float(first)

    def read(self, sensor: dict[str, Any]) -> SensorReading:
        if not self._which("nvidia-smi"):
            return SensorReading(None, "missing", "nvidia-smi not found")
        query = sensor.get("query")
        if not isinstance(query, str) or not query:
            return SensorReading(None, "error", "sensor has no 'query'")
        denom_query = sensor.get("denominator_query")
        try:
            num = self._query(query)
            if denom_query is not None:
                if not isinstance(denom_query, str) or not denom_query:
                    return SensorReading(None, "error", "invalid 'denominator_query'")
                den = self._query(denom_query)
                value = (num / den) if den else None
            else:
                value = num
        except (OSError, subprocess.SubprocessError, ValueError, IndexError, ZeroDivisionError) as exc:
            return SensorReading(None, "error", f"nvidia-smi: {exc}")
        return SensorReading(value, "ok")
