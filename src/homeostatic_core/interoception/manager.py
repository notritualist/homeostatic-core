"""
src/homeostatic_core/interoception/manager.py

Interoception manager: reads real substrate sensors, normalizes them, aggregates
across servers and writes group A fields plus viability_margin into h_t.

Pipeline (per fast tick):
  enabled local servers -> per-sensor SensorReading via drivers
  -> normalize per server (§9.2) -> aggregate over the active subset (max / weighted_mean)
  -> fallback: stale -> assume_danger (1.0); missing/error/skipped/None -> hold_last
  -> overwrite h.intero_* and h.viability_margin (§8.7), never a gradient update.

Semantics (docs/hardware_requirements.md §5.6):
  * a sensor missing from every enabled server -> skipped -> hold_last 0.0;
  * a sensor whose enabled carrier stops producing fresh values past
    stale_after_ms -> assume_danger (1.0) -> PROTECTION;
  * missing/error/None -> hold_last (last value, start 0.0), NOT danger.

Timing is injectable (``time_fn``) so stale tests are deterministic without sleep.
"""

import logging
import platform
import socket
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable, Mapping, Optional

import yaml

from ..types import StateVector
from .drivers import BaseDriver, SensorReading, build_default_drivers
from .normalizer import normalize

__version__ = "1.0.0"
__description__ = "Interoception manager: poll, normalize, aggregate, update h_t"

# Логгер для модуля
logger = logging.getLogger(__name__)

# Конфиг интероцепции лежит внутри пакета рядом с genome.yaml.
DEFAULT_CONFIG_PATH = (
    Path(__file__).resolve().parent.parent / "configs" / "interoception_config.yaml"
)

# 13 полей группы A (§3) — их менеджер перезаписывает на fast-тике.
INTERO_FIELDS = (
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
)

# Хосты, означающие «эта же машина».
_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", "0.0.0.0"}


def _as_float(value: Any) -> Optional[float]:
    """Возвращает float для int/float (кроме bool), иначе None.

    Нужно, чтобы безопасно брать safe_max/danger_max из YAML: если поле не число
    или отсутствует — вернём None и пропустим сенсор, а не упадём в float(None).
    """
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return None


@dataclass
class InteroceptionSnapshot:
    """Снимок интероцепции на тике.

    values   — нормализованные значения по всем 13 полям группы A;
    statuses — итог по сенсору: satisfied | hold_last | assume_danger | skipped;
    margin   — viability_margin (§8.7) по текущим значениям.
    """

    values: dict[str, float]
    statuses: dict[str, str]
    margin: float


class InteroceptionManager:
    """Поллит датчики, нормализует, агрегирует и обновляет h_t.

    ``config`` — путь к YAML или уже распарсенный dict (удобно в тестах).
    ``time_fn`` инжектируется для детерминированных stale-тестов (без sleep).
    ``drivers`` — словарь {driver_name: BaseDriver}; по умолчанию свежий набор.
    """

    def __init__(
        self,
        config: Any,
        *,
        knee: float = 0.8,
        danger_norm: float = 1.0,
        drivers: Optional[Mapping[str, BaseDriver]] = None,
        time_fn: Callable[[], float] = time.time,
    ) -> None:
        self._config = config if isinstance(config, dict) else self._load_yaml(config)
        self._knee = float(knee)
        self._danger = float(danger_norm)
        self._drivers: Mapping[str, BaseDriver] = (
            drivers if drivers is not None else build_default_drivers()
        )
        self._time = time_fn
        fallback = self._config.get("fallback") or {}
        self._stale_after_ms = float(fallback.get("stale_after_ms", 30000))
        # Память по сенсору: последнее свежее значение и время последнего ok.
        self._last_value: dict[str, float] = {}
        self._last_ok_ts: dict[str, float] = {}

    # ------------------------------------------------------------------
    # Публичный API
    # ------------------------------------------------------------------
    def collect(self, tick: int) -> InteroceptionSnapshot:
        """Опрашивает все enabled-локальные серверы и собирает снимок на тике.

        ``tick`` нужен как метка (для логов/аудита); время берётся из ``time_fn``.
        """
        now = self._time()
        per_key: dict[str, list[tuple[dict[str, Any], dict[str, Any], SensorReading]]] = {}
        for server in self._config.get("servers") or []:
            if not bool(server.get("enabled", True)):
                continue
            name = server.get("name", "?")
            if not self._is_local(server.get("host")):
                logger.warning(
                    "remote server %r skipped: transport not implemented in 0.6b", name
                )
                continue
            for sensor in server.get("sensors") or []:
                key = sensor.get("key")
                if not key:
                    continue
                driver = self._drivers.get(sensor.get("driver"))
                if driver is None:
                    reading = SensorReading(None, "error", f"unknown driver {sensor.get('driver')!r}")
                else:
                    reading = driver.read(sensor)
                if reading.status == "error":
                    logger.warning("sensor %s on %s error: %s", key, name, reading.note)
                per_key.setdefault(key, []).append((server, sensor, reading))

        values: dict[str, float] = {}
        statuses: dict[str, str] = {}
        for key, entries in per_key.items():
            value, status = self._resolve(key, entries, now)
            values[key] = value
            statuses[key] = status

        # Поля, которые не несёт ни один enabled-сервер → skipped → hold_last.
        for field in INTERO_FIELDS:
            if field not in values:
                values[field] = self._last_value.get(field, 0.0)
                statuses[field] = "skipped"

        margin = self._margin(values)
        return InteroceptionSnapshot(values=values, statuses=statuses, margin=margin)

    def apply(self, h: StateVector, tick: int) -> StateVector:
        """Перезаписывает intero_* и viability_margin в h (overwrite, не градиент).

        Возвращает НОВЫЙ StateVector; исходный не мутируется. Остальные поля
        (ресурсы, эпистемические, ко-регуляция и т.д.) остаются как были.
        """
        snapshot = self.collect(tick)
        updates = dict(snapshot.values)
        updates["viability_margin"] = snapshot.margin
        return replace(h, **updates)

    # ------------------------------------------------------------------
    # Внутренняя логика
    # ------------------------------------------------------------------
    def _resolve(
        self,
        key: str,
        entries: list[tuple[dict[str, Any], dict[str, Any], SensorReading]],
        now: float,
    ) -> tuple[float, str]:
        """Сводит показания одного сенсора со всех серверов → (значение, статус).

        Свежие ok-значения нормализуются (§9.2) и агрегируются (max / weighted_mean)
        по активному подмножеству. Если свежих ok нет: датчик «молчал» дольше
        stale_after_ms → assume_danger (1.0), иначе hold_last (последнее значение).
        """
        norms: list[tuple[float, float, str]] = []
        for server, sensor, reading in entries:
            if reading.status == "ok" and reading.value is not None:
                safe = _as_float(sensor.get("safe_max"))
                danger = _as_float(sensor.get("danger_max"))
                if safe is None or danger is None:
                    continue
                try:
                    norm = normalize(float(reading.value), safe, danger)
                except (TypeError, ValueError):
                    continue
                weight = float(server.get("weight", 1.0))
                norms.append((norm, weight, str(sensor.get("aggregate", "max"))))

        if norms:
            aggregate = norms[0][2]
            if aggregate == "weighted_mean":
                total_w = sum(w for _, w, _ in norms)
                value = sum(n * w for n, w, _ in norms) / total_w if total_w else 0.0
            else:  # max (по умолчанию)
                value = max(n for n, _, _ in norms)
            self._last_value[key] = value
            self._last_ok_ts[key] = now
            return value, "satisfied"

        last_ts = self._last_ok_ts.get(key)
        if last_ts is not None and (now - last_ts) > (self._stale_after_ms / 1000.0):
            return 1.0, "assume_danger"
        return self._last_value.get(key, 0.0), "hold_last"

    def _margin(self, values: dict[str, float]) -> float:
        """viability_margin по §8.7: d_i = clip((θ − x_i)/(θ − knee), 0, 1); M = min d_i."""
        denom = self._danger - self._knee
        if denom <= 0:
            return 0.0
        margin = 1.0
        for field in INTERO_FIELDS:
            d = (self._danger - values.get(field, 0.0)) / denom
            if d < 0.0:
                d = 0.0
            elif d > 1.0:
                d = 1.0
            if d < margin:
                margin = d
        return margin

    @staticmethod
    def _load_yaml(path: Any) -> dict[str, Any]:
        """Читает YAML-конфиг интероцепции; отсутствие файла — понятная ошибка."""
        config_path = Path(path)
        if not config_path.exists():
            raise FileNotFoundError(f"interoception config not found: {config_path}")
        with config_path.open("r", encoding="utf-8") as fh:
            return yaml.safe_load(fh) or {}

    @staticmethod
    def _is_local(host: Any) -> bool:
        """Локальный ли сервер: loopback, имя текущей машины или её hostname."""
        if not host:
            return True
        name = str(host).strip().lower()
        if name in _LOCAL_HOSTS:
            return True
        node = platform.node().lower()
        names = {node, node.split(".")[0], socket.gethostname().lower()}
        return name in names

