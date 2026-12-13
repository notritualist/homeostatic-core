"""
src/homeostatic_core/valence.py

Valence computer: affective tagging of events (phase 0.7).

ValenceComputer turns the change of free energy and viability margin between
two ticks into a scalar in [-1, 1] with a text label, exactly per §5:
v_raw = -tanh(dF / kappa_F) + lambda_V * tanh(dM / kappa_M), a block-entry
bonus, a Tier 0 violation override to -1 and a clip to [-1, 1]. It also
provides replay_priority, the event ordering used by sleep replay (§5).

Valence is a marker, not a decision maker: it tags events and prioritises
replay, it never chooses actions.
"""

__version__ = "1.0.0"
__description__ = "Valence computation and replay priority"

import logging
import math
from typing import TYPE_CHECKING

from homeostatic_core.types import Valence, ValenceLabel

if TYPE_CHECKING:  # Импорт только для подсказок типов, чтобы не тянуть psycopg.
    from homeostatic_core.genome_registry import GenomeRegistry


# Логгер для модуля
logger = logging.getLogger(__name__)


class ValenceComputer:
    """Считает валентность и приоритет replay (§5).

    Коэффициенты (kappa_F, kappa_M, lambda_V, deadzone, band_entry_bonus)
    читаются из генома (get_valence_params) один раз в конструкторе.
    """

    def __init__(self, genome: "GenomeRegistry") -> None:
        params = genome.get_valence_params()
        self._kappa_f = float(params["kappa_F"])
        self._kappa_m = float(params["kappa_M"])
        self._lambda_v = float(params["lambda_V"])
        self._deadzone = float(params["deadzone"])
        self._band_bonus = float(params["band_entry_bonus"])

    def compute(
        self,
        F_prev: float,
        F_t: float,
        margin_prev: float,
        margin_t: float,
        invariant_violated: bool,
        band_entry: bool,
    ) -> Valence:
        """Возвращает валентность тика по формуле §5.

        Логика:
        - нарушение Tier 0 форсирует v_raw = -1 (override), бонус игнорируется;
        - иначе v_raw = -tanh((F_t-F_prev)/kappa_F)
                          + lambda_V * tanh((margin_t-margin_prev)/kappa_M);
        - при входе переменной в полосу (band_entry) добавляется +0.2;
        - scalar = clip(v_raw, -1, 1);
        - метка по deadzone: > +deadzone → positive, < -deadzone → negative,
          иначе neutral.
        """
        if invariant_violated:
            # Реальная опасность перекрывает любую арифметику: v_raw = -1.
            raw = -1.0
        else:
            d_f = (float(F_t) - float(F_prev)) / self._kappa_f
            d_m = (float(margin_t) - float(margin_prev)) / self._kappa_m
            # Свободная энергия растёт → отрицательно; запас растёт → положительно.
            raw = -math.tanh(d_f) + self._lambda_v * math.tanh(d_m)
            if band_entry:
                raw += self._band_bonus
        scalar = min(1.0, max(-1.0, raw))
        if scalar > self._deadzone:
            label = ValenceLabel.POSITIVE
        elif scalar < -self._deadzone:
            label = ValenceLabel.NEGATIVE
        else:
            label = ValenceLabel.NEUTRAL
        return Valence(scalar=scalar, label=label)

    def replay_priority(
        self,
        valence: Valence,
        age_ticks: int,
        surprise: float,
        half_life: float = 1000.0,
    ) -> float:
        """Приоритет replay: |v| · 0.5^(age/half_life) · (1 + surprise) (§5).

        ``half_life`` — параметр (в спеке 1000 было жёстко зашито в тело
        формулы). 0.5^(age/half_life) — коэффициент забывания: чем старше
        событие, тем ниже приоритет; (1 + surprise) — чем неожиданнее, тем
        важнее.
        """
        decay = 0.5 ** (age_ticks / half_life)
        return abs(valence.scalar) * decay * (1.0 + surprise)
