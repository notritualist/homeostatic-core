"""
src/homeostatic_core/coregulation.py

Co-regulation manager: trusted caregiver channels, separation, repair and
internalization (phase 0.8).

The manager models the regulatory dyad of Phase 0: a set of trusted channels,
each with its own reliability, live trust, physical separation and availability.
Contact resets separation and restores proximity; time apart raises separation
and decays proximity; a breach lowers trust. Repair need is detected per channel,
and autonomy grows as co-regulation is internalized (regulatory_support falls
from initial_support to target_support while the internalization index rises).

Timing is physical for state dynamics: update(h, now_ts) uses UNIX seconds, while
advance_internalization(..., tick) uses loop ticks (plasticity windows are
tick-based). Trust changes only on events, never passively with time. StateVector
is an immutable snapshot: update() returns a new vector via dataclasses.replace.
"""

__version__ = "1.1.0"
__description__ = "Co-regulation: trusted channels, separation, repair, internalization, log restore"

import logging
import math
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

import yaml

from homeostatic_core.errors import ConfigError
from homeostatic_core.types import Action, CoreAction, StateVector

if TYPE_CHECKING:  # Импорт только для подсказок типов, чтобы не тянуть psycopg.
    from homeostatic_core.genome_registry import GenomeRegistry


# Логгер для модуля
logger = logging.getLogger(__name__)

# Конфиг ко-регуляции лежит внутри пакета рядом с genome.yaml.
DEFAULT_CONFIG_PATH = (
    Path(__file__).resolve().parent / "configs" / "coregulation_config.yaml"
)

# Три переменные, которые интернализуются (онтогенез §10.2).
_INTERNALIZATION_VARS = ("sigma_user", "sigma_self", "sigma_world")

# События, означающие, что канал ОТКЛЮЧЁН (is_active=False). Используются при
# восстановлении канала из журнала V007 при рестарте (§0.5): отдельной колонки
# is_active в таблице нет, поэтому состояние выводится из строки event.
_INACTIVE_EVENTS = frozenset({"separation", "rupture"})


@dataclass
class TrustedChannel:
    """Публичный data-only снапшот канала (5 полей §7). Динамику не хранит.

    Живые значения (trust/separation/proximity) держит CoregulationManager во
    внутреннем _ChannelState, поэтому вызывающий код не может их обойти.
    """

    channel_id: str
    reliability: float
    last_contact_ts: Optional[float]
    is_active: bool
    breach_count: int


@dataclass
class _ChannelState:
    """Внутреннее состояние канала: trust/separation/proximity + breach_count.

    breach_count — float («накопленная вина»), потому что медленно забывается
    со временем (decay_per_sec), а не дискретно.
    """

    reliability: float
    last_contact_ts: Optional[float]
    is_active: bool
    breach_count: float
    trust: float
    separation: float
    proximity: float


def _load_yaml(path: Any) -> dict[str, Any]:
    """Читает YAML ко-регуляции; корень обязан быть словарём."""
    resolved = Path(path)
    if not resolved.is_file():
        raise ConfigError(f"coregulation config not found: {resolved}")
    try:
        with resolved.open("r", encoding="utf-8") as stream:
            data = yaml.safe_load(stream) or {}
    except yaml.YAMLError as exc:
        raise ConfigError(f"invalid coregulation YAML in {resolved}: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(
            f"coregulation YAML root must be a mapping, got {type(data).__name__}"
        )
    return data


class CoregulationManager:
    """Доверенные каналы, сепарация, починка, интернализация (§0.8, §8.6).

    ``config`` — путь к YAML или уже разобранный dict (для тестов).
    ``genome`` — read-only реестр генома: initial_support / target_support / eta
    интернализации и окно пластичности coregulation.

    Состояние между вызовами: ``_channels`` (живая динамика каналов),
    ``_internalization`` (I по трём переменным) и физическое время
    ``_last_update_ts`` / ``_now_ts`` (UNIX-секунды).
    """

    def __init__(
        self,
        config: Any = None,
        genome: Optional["GenomeRegistry"] = None,
    ) -> None:
        self._config = (
            config if isinstance(config, dict) else _load_yaml(config or DEFAULT_CONFIG_PATH)
        )
        self._genome = genome
        caregivers = self._config.get("caregivers") or {}
        self._default_reliability = float(caregivers.get("default_reliability", 0.80))
        self._reliability_min = float(caregivers.get("reliability_min", 0.10))
        self._reliability_max = float(caregivers.get("reliability_max", 1.00))
        sep = self._config.get("separation") or {}
        self._sep_rate = float(sep.get("rate_per_sec", 0.005))
        self._sep_reset_on_contact = bool(sep.get("reset_on_contact", True))
        self._threshold_repair = float(sep.get("threshold_repair", 0.50))
        prox = self._config.get("proximity") or {}
        self._prox_decay = float(prox.get("decay_per_sec", 0.010))
        self._prox_boost = float(prox.get("boost_on_contact", 1.00))
        self._prox_initial = float(prox.get("initial", 1.00))
        trust = self._config.get("trust") or {}
        self._trust_update_rate = float(trust.get("update_rate", 0.10))
        self._penalty_on_breach = float(trust.get("penalty_on_breach", 0.15))
        breach = self._config.get("breach") or {}
        self._breach_decay = float(breach.get("decay_per_sec", 0.0005))
        repair = self._config.get("repair") or {}
        self._repair_action_name = str(repair.get("action", "query_user"))

        self._channels: dict[str, _ChannelState] = {}
        self._internalization: dict[str, float] = {name: 0.0 for name in _INTERNALIZATION_VARS}
        self._last_update_ts: Optional[float] = None
        self._now_ts: float = 0.0

    # ------------------------------------------------------------------
    # Регистрация и события канала
    # ------------------------------------------------------------------
    def register_caregiver(self, channel_id: str, reliability: Optional[float] = None) -> None:
        """Регистрирует caregiver (trust=clamp(reliability)); повторно — ValueError."""
        if channel_id in self._channels:
            raise ValueError(f"caregiver {channel_id!r} is already registered")
        rel = self._default_reliability if reliability is None else float(reliability)
        rel = min(self._reliability_max, max(self._reliability_min, rel))
        self._channels[channel_id] = _ChannelState(
            reliability=rel,
            last_contact_ts=None,
            is_active=True,
            breach_count=0.0,
            trust=rel,
            separation=0.0,
            proximity=self._prox_initial,
        )
        logger.info("Caregiver %s registered with reliability %.3f", channel_id, rel)

    def _require(self, channel_id: str) -> _ChannelState:
        """Возвращает состояние канала или ValueError (канал не зарегистрирован)."""
        if channel_id not in self._channels:
            raise ValueError(f"unknown caregiver {channel_id!r}")
        return self._channels[channel_id]

    def on_contact(self, channel_id: str) -> None:
        """Контакт: сброс separation, proximity=boost, EMA trust к reliability.

        На неактивном канале контакт запрещён (сначала reactivate): нельзя
        «починить» отключённый канал, просто коснувшись его.
        """
        state = self._require(channel_id)
        if not state.is_active:
            raise ValueError(
                f"channel {channel_id!r} is inactive; call reactivate() first"
            )
        state.last_contact_ts = self._now_ts
        if self._sep_reset_on_contact:
            state.separation = 0.0
        state.proximity = self._prox_boost
        state.trust = state.trust + self._trust_update_rate * (state.reliability - state.trust)
        logger.debug("Contact on %s: trust %.3f", channel_id, state.trust)

    def on_separation(self, channel_id: str) -> None:
        """Разрыв контакта: канал неактивен. separation/proximity не трогаем."""
        state = self._require(channel_id)
        state.is_active = False

    def on_breach(self, channel_id: str) -> None:
        """Нарушение доверия: trust падает (пол reliability_min), breach_count растёт."""
        state = self._require(channel_id)
        state.last_contact_ts = self._now_ts
        state.breach_count += 1.0
        state.trust = max(self._reliability_min, state.trust - self._penalty_on_breach)
        logger.debug("Breach on %s: trust %.3f", channel_id, state.trust)

    def reactivate(self, channel_id: str) -> None:
        """Возвращает неактивный канал в работу (способ после on_separation)."""
        self._require(channel_id).is_active = True

    # ------------------------------------------------------------------
    # Тик: физическое время
    # ------------------------------------------------------------------
    def update(self, h: StateVector, now_ts: float) -> StateVector:
        """Продвигает время: separation↑, proximity↓, breach затухает.

        ``now_ts`` — UNIX-секунды; первый вызов даёт dt=0 (часы заводятся).
        Возвращает НОВЫЙ StateVector (исходный не мутируется):
        separation=min(sep_i), proximity=max(prox_i), trust=mean(trust_i),
        internalization=mean(_I). Без каналов separation=proximity=0, trust не трогаем.
        """
        now = float(now_ts)
        dt = 0.0 if self._last_update_ts is None else max(0.0, now - self._last_update_ts)
        self._last_update_ts = now
        self._now_ts = now

        for state in self._channels.values():
            state.separation = min(1.0, state.separation + self._sep_rate * dt)
            state.proximity = max(0.0, state.proximity * math.exp(-self._prox_decay * dt))
            state.breach_count = max(0.0, state.breach_count - self._breach_decay * dt)

        updates: dict[str, float] = {}
        if self._channels:
            states = self._channels.values()
            updates["coreg_separation"] = min(s.separation for s in states)
            updates["coreg_proximity"] = max(s.proximity for s in states)
            updates["coreg_trust"] = sum(s.trust for s in states) / len(self._channels)
        else:
            updates["coreg_separation"] = 0.0
            updates["coreg_proximity"] = 0.0
        updates["coreg_internalization"] = sum(self._internalization.values()) / len(
            self._internalization
        )
        return replace(h, **updates)

    def needs_repair(self, h: StateVector) -> bool:
        """True, если ВСЕ caregivers далеко (sep > threshold); один рядом — False.

        ``h`` принимается для совместимости интерфейса; решение — по живым каналам.
        """
        if not self._channels:
            return False
        return all(s.separation > self._threshold_repair for s in self._channels.values())

    def repair_action(self) -> CoreAction:
        """Действие починки (Phase 0.8 — query_user, §0.8).

        confidence = 0.5 + 0.5·min(1, sep/threshold): выше сепарация — увереннее.
        """
        separation = (
            min(s.separation for s in self._channels.values()) if self._channels else 0.0
        )
        if self._threshold_repair > 0.0:
            ratio = min(1.0, separation / self._threshold_repair)
        else:
            ratio = 1.0
        separated_ids = [
            cid for cid, s in self._channels.items() if s.separation > self._threshold_repair
        ]
        return CoreAction(
            action_type=Action(self._repair_action_name),
            parameters={"channel_ids": separated_ids, "reason": "repair"},
            confidence=0.5 + 0.5 * ratio,
            reasoning="separation high",
            source="coregulation",
        )

    # ------------------------------------------------------------------
    # Интернализация (§8.6)
    # ------------------------------------------------------------------
    def regulatory_support(self, variable: str) -> float:
        """support = initial_support + (target_support - initial_support)·I (§8.6).

        I=0 → initial_support (сколько поддержки даёт caregiver в начале),
        I=1 → target_support (сколько остаётся даже при полной автономии).
        """
        if self._genome is None:
            raise RuntimeError("regulatory_support requires a genome")
        if variable not in self._internalization:
            raise ValueError(f"unknown internalization variable {variable!r}")
        params = self._genome.get_internalization(variable)
        initial = float(params["initial_support"])
        target = float(params["target_support"])
        return initial + (target - initial) * self._internalization[variable]

    def advance_internalization(self, variable: str, self_success_rate: float, tick: int) -> float:
        """I←min(1, I + eta_eff·R_self) (§8.6); eta_eff=eta·mult в окне пластичности.

        Окно пластичности coregulation считается в ТИКАХ (open ≤ tick < close),
        а не по now_ts. Возвращает новое I.
        """
        if self._genome is None:
            raise RuntimeError("advance_internalization requires a genome")
        if variable not in self._internalization:
            raise ValueError(f"unknown internalization variable {variable!r}")
        eta = float(self._genome.get_internalization(variable)["eta"])
        window = self._genome.get_plasticity_window("coregulation")
        in_window = window.open_tick <= int(tick) and (
            window.close_tick is None or int(tick) < window.close_tick
        )
        eta_eff = eta * (window.rate_multiplier if in_window else 1.0)
        new_value = min(
            1.0, self._internalization[variable] + eta_eff * float(self_success_rate)
        )
        self._internalization[variable] = new_value
        return new_value

    def internalization(self, variable: str) -> float:
        """Текущий индекс интернализации variable (read-only)."""
        if variable not in self._internalization:
            raise ValueError(f"unknown internalization variable {variable!r}")
        return self._internalization[variable]

    # ------------------------------------------------------------------
    # Восстановление состояния (рестарт: продолжение контура, §0.5)
    # ------------------------------------------------------------------
    def internalization_detail(self) -> dict[str, float]:
        """Копия пер-переменных индексов I (для metadata рестарта, §0.5)."""
        return dict(self._internalization)

    def restore_internalization(self, detail: dict[str, float]) -> None:
        """Восстанавливает пер-переменную I из metadata.internalization_detail.

        ``detail`` — словарь {имя переменной: I}. Неизвестные ключи игнорируются,
        отсутствующие переменные остаются 0.0 (штатный старт). Значения зажимаются
        в [0, 1]. В историю ничего не пишем: это восстановление производного
        прогресса (§8.6), а не новое событие.
        """
        for name in _INTERNALIZATION_VARS:
            if name in detail:
                self._internalization[name] = min(1.0, max(0.0, float(detail[name])))

    def restore_from_log(self, db) -> None:
        """Восстанавливает каналы из hc_coregulation_log (V007) при рестарте.

        Берём ПОСЛЕДНЮЮ строку на каждый channel_id (``DISTINCT ON ... ORDER BY
        id DESC``) и заново собираем ``_ChannelState``:

        - ``trust``/``separation``/``proximity`` — из строки журнала
          (пер-канальные, их пишет ``log_event``);
        - ``is_active`` — из ``event``: separation/rupture → False, иначе True
          (отдельной колонки is_active в V007 нет);
        - ``reliability`` — колонки нет, берём trust, зажатый в допустимый
          диапазон (как стартовую надёжность канала);
        - ``breach_count``/``last_contact_ts`` — не персистентятся → 0.0 / None.

        Пер-переменная интернализация здесь НЕ трогается: она живёт в
        ``metadata.internalization_detail`` и восстанавливается отдельно через
        ``restore_internalization``. В историю метод ничего не пишет.
        """
        sql = """
            SELECT DISTINCT ON (channel_id)
                channel_id, event, proximity, separation, trust
            FROM homeostatic_core.hc_coregulation_log
            ORDER BY channel_id, id DESC
        """
        with db.connect() as conn:
            rows = conn.execute(sql).fetchall()

        restored = 0
        for row in rows:
            channel_id = str(row[0])
            event = str(row[1])
            trust = float(row[4])
            self._channels[channel_id] = _ChannelState(
                reliability=min(
                    self._reliability_max, max(self._reliability_min, trust)
                ),
                last_contact_ts=None,
                is_active=event not in _INACTIVE_EVENTS,
                breach_count=0.0,
                trust=trust,
                separation=float(row[3]),
                proximity=float(row[2]),
            )
            restored += 1
        logger.info("Co-regulation channels restored from log: %s", restored)

    def channel_snapshot(self, channel_id: str) -> TrustedChannel:
        """Публичный 5-полевой снимок канала; breach_count приводится к int."""
        state = self._require(channel_id)
        return TrustedChannel(
            channel_id=channel_id,
            reliability=state.reliability,
            last_contact_ts=state.last_contact_ts,
            is_active=state.is_active,
            breach_count=int(state.breach_count),
        )

    # ------------------------------------------------------------------
    # Журнал (тонкий; тесты 0.8 без БД, интеграция — 0.10c)
    # ------------------------------------------------------------------
    def log_event(self, db, tick: int, channel_id: str, event: str, h: StateVector) -> None:
        """Пишет событие канала в hc_coregulation_log (V007).

        Значения — ПЕР-КАНАЛЬНЫЕ (proximity/separation/trust ИМЕННО этого
        канала), а не агрегаты из ``h``: ``restore_from_log`` читает их и должен
        получить состояние конкретного канала. ``internalization`` пишется как
        средняя по трём переменным (колонка одна, REAL).
        ``h`` оставлен в сигнатуре для обратной совместимости, но больше не
        используется: снимок берётся из живого канала.

        V007 не имеет колонки breach_count, поэтому при breach число кодируется
        в строке ``event`` (например, "breach:3"). Колонки is_active тоже нет —
        состояние выводится из ``event`` при восстановлении (_INACTIVE_EVENTS).
        """
        state = self._require(channel_id)
        internalization_mean = sum(self._internalization.values()) / len(
            self._internalization
        )
        with db.connect() as conn:
            conn.execute(
                """
                INSERT INTO homeostatic_core.hc_coregulation_log
                    (tick, channel_id, event, proximity, separation, trust, internalization)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    tick,
                    channel_id,
                    event,
                    float(state.proximity),
                    float(state.separation),
                    float(state.trust),
                    float(internalization_mean),
                ),
            )


__all__ = ["CoregulationManager", "TrustedChannel"]
