"""
src/homeostatic_core/modes.py

Mode system: the discrete gate between PROTECTION / EXPLORATION / STABILITY.

ModeSystem maps threat, band error and violations to one of three modes per §6.
Soft transitions (threat > 0.5, separation > 0.7, band error > 0.15) require the
new condition to hold for min_dwell_ticks consecutive ticks (hysteresis against
flapping). A Tier 0 violation, by contrast, switches to PROTECTION immediately:
real danger must not wait for the dwell window. The system also exposes the
allowed actions, the layer schedule and the raw stability tick counter that
feeds GainStats.t_stable.

NOTE (§4.3 vs §8.3): dwell = 1 + floor(10·g4) is implemented by GainSystem.
get_dwell_ticks, but wiring it here (instead of min_dwell_ticks) was verified to
break the §8.3 convergence invariant (F→0): at rest g4→1.0 gives dwell≈11, so a
gentle substrate never enters EXPLORATION, sigma_user/sigma_world stay out of
band and the free-energy floor rises (~0.113 > 0.1). Wiring g4-dwell needs a
companion boot/exploration policy decision first; deferred (see tests/known_inert).
"""

__version__ = "1.1.1"
__description__ = "Three-mode gate with min_dwell hysteresis, immediate protection on violation, restart restore; g4-dwell deferred (§4.3 vs §8.3)"

import logging
from typing import TYPE_CHECKING, Iterable

from homeostatic_core.invariants import band_errors
from homeostatic_core.types import Action, Mode

if TYPE_CHECKING:  # Импорт только для подсказок типов, чтобы не тянуть psycopg.
    from homeostatic_core.genome_registry import GenomeRegistry
    from homeostatic_core.types import GainVector, StateVector


# Логгер для модуля
logger = logging.getLogger(__name__)

# Команда медленному слою по режимам (§6).
_SLOW_SCHEDULE = {
    Mode.PROTECTION: "micro_active",
    Mode.EXPLORATION: "active",
    Mode.STABILITY: "sleep_cycle",
}

# Множители fast-тика, не заданные отдельным ключом генома:
# EXPLORATION и medium всегда 1.0 (PROTECTION/STABILITY — из генома).
_EXPLORATION_FAST_MULTIPLIER = 1.0
_MEDIUM_MULTIPLIER = 1.0

# Доступные действия по режимам (§6). Всегда подмножества ACTIVE_ACTIONS:
# REFUSE недоступен контроллеру до Фазы 3.
_ALLOWED = {
    Mode.PROTECTION: frozenset({Action.WAIT, Action.QUERY_USER, Action.SAFE_PROBE}),
    Mode.EXPLORATION: frozenset({
        Action.WAIT,
        Action.QUERY_USER,
        Action.SELF_PROBE,
        Action.CALL_MODEL,
        Action.CALL_INTERNET,
    }),
    Mode.STABILITY: frozenset({Action.WAIT, Action.SELF_PROBE}),
}


class ModeSystem:
    """Дискретный гейт режимов с гистерезисом (§6).

    Состояние между вызовами:
    - ``_current`` — текущий режим (старт STABILITY);
    - ``_counter`` — сколько тиков подряд держится условие НОВОГО режима;
    - ``_ticks_in_current`` — сколько тиков длится текущий режим (для T_stable).
    """

    def __init__(self, genome: "GenomeRegistry") -> None:
        params = genome.get_mode_params()
        self._threat_threshold = float(params["protection_threat_threshold"])
        self._separation_threshold = float(params["protection_separation_threshold"])
        self._exploration_threshold = float(params["exploration_error_threshold"])
        self._min_dwell = int(params["min_dwell_ticks"])
        layers = genome.get_layer_params()
        self._fast_threat_multiplier = float(layers["fast_threat_multiplier"])
        self._fast_stability_multiplier = float(layers["fast_stability_multiplier"])
        self._setpoints = genome.get_setpoints()

        self._current = Mode.STABILITY
        self._counter = 0
        self._ticks_in_current = 0

    # ------------------------------------------------------------------
    # Состояние (только чтение)
    # ------------------------------------------------------------------
    @property
    def ticks_in_current(self) -> int:
        """Сколько тиков подряд длится текущий режим (сырое, для T_stable).

        Нормализация в [0,1] для GainStats.t_stable — задача вызывающего:
        ``min(1.0, ticks_in_current / (min_dwell_ticks * 10))``.
        """
        return self._ticks_in_current

    def current(self) -> Mode:
        """Возвращает текущий режим без изменения состояния."""
        return self._current

    # ------------------------------------------------------------------
    # Восстановление состояния (рестарт: продолжение контура, §0.5)
    # ------------------------------------------------------------------
    def restore(self, mode: Mode, ticks_in_current: int = 0) -> None:
        """Устанавливает режим и счётчики БЕЗ вызова ``evaluate`` (§0.5).

        Нужен при рестарте: живой контур продолжается, а не начинается заново.
        Восстанавливаются ``_current`` (режим последнего тика) и
        ``_ticks_in_current`` (сколько тиков он длится — для нормализации
        T_stable в GainStats). ``_counter`` гистерезиса сбрасывается в 0:
        условие НОВОГО режима ещё не подтверждено, поэтому следующая смена
        режима потребует полного ``min_dwell_ticks``.

        ``ticks_in_current`` в журнале не персистентен, поэтому по умолчанию 0;
        это влияет только на нормализацию T_stable первого тика, но НЕ на
        корректность гистерезиса (тот держится на ``_current``/``_counter``).
        """
        self._current = mode
        self._ticks_in_current = int(ticks_in_current)
        self._counter = 0
        logger.debug(
            "ModeSystem restored: mode=%s ticks_in_current=%s",
            mode.value,
            ticks_in_current,
        )

    # ------------------------------------------------------------------
    # Выбор режима
    # ------------------------------------------------------------------
    def _compute_target(
        self,
        h: "StateVector",
        gains: "GainVector",
        violations: list[str],
    ) -> Mode:
        """Целевой режим по текущему состоянию (без гистерезиса).

        Порядок приоритетов §6:
        1) любое Tier 0 нарушение → PROTECTION;
        2) threat > 0.5 или separation > 0.7 → PROTECTION;
        3) band_error > 0.15 → EXPLORATION (threat уже проверен выше);
        4) иначе STABILITY.
        """
        if violations:
            return Mode.PROTECTION
        if (
            gains.threat_gain > self._threat_threshold
            or h.coreg_separation > self._separation_threshold
        ):
            return Mode.PROTECTION
        band = sum(band_errors(h, self._setpoints).values())
        if band > self._exploration_threshold:
            return Mode.EXPLORATION
        return Mode.STABILITY

    def evaluate(
        self,
        h: "StateVector",
        gains: "GainVector",
        violations: Iterable[str],
    ) -> Mode:
        """Обновляет режим на тике и возвращает текущий режим (§6).

        Логика:
        - Tier 0 нарушение → НЕМЕДЛЕННЫЙ PROTECTION (гистерезис не ждём:
          реальная опасность не терпит min_dwell_ticks);
        - иначе мягкие переходы (threat/separation/band_error) требуют
          удержания нового условия min_dwell_ticks тиков подряд;
        - ``_ticks_in_current`` увеличивается каждый вызов и сбрасывается при
          смене режима.
        """
        violation_list = list(violations)
        target = self._compute_target(h, gains, violation_list)

        if violation_list:
            # Реальная опасность: меняем режим сразу, счётчик гистерезиса сброшен.
            if self._current != Mode.PROTECTION:
                self._current = Mode.PROTECTION
                self._ticks_in_current = 0
            self._counter = 0
        elif target == self._current:
            # Условие текущего режима держится — гистерезис обнуляем.
            self._counter = 0
        else:
            # Условие нового режима держится ещё один тик.
            self._counter += 1
            if self._counter >= self._min_dwell:
                self._current = target
                self._counter = 0
                self._ticks_in_current = 0

        self._ticks_in_current += 1
        return self._current

    # ------------------------------------------------------------------
    # Планировщик и множества действий
    # ------------------------------------------------------------------
    def allowed_actions(self, mode: Mode) -> set[Action]:
        """Возвращает действия, доступные в режиме (§6).

        Это всегда подмножество ACTIVE_ACTIONS; REFUSE выдаёт только щит.
        """
        return set(_ALLOWED[mode])

    def layer_schedule(self, mode: Mode) -> dict[str, object]:
        """Расписание слоёв для режима (§6).

        Возвращает множитель fast-тика (из генома для PROTECTION/STABILITY,
        1.0 для EXPLORATION), множитель medium (1.0) и команду слою slow.
        """
        if mode == Mode.PROTECTION:
            fast = self._fast_threat_multiplier
        elif mode == Mode.STABILITY:
            fast = self._fast_stability_multiplier
        else:
            fast = _EXPLORATION_FAST_MULTIPLIER
        return {
            "fast": fast,
            "medium": _MEDIUM_MULTIPLIER,
            "slow": _SLOW_SCHEDULE[mode],
        }
