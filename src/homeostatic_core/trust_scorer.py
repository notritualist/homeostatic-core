"""
src/homeostatic_core/trust_scorer.py

Per-query-type trust weights: TrustScorer (phase 0.9a).

TrustScorer keeps one trust weight w^q per query type (user, internet, model,
self_probe) and updates it towards the observed agreement between prediction
and outcome (§8.5). The update is an additive EMA per channel:

    w <- w + beta * (agreement - w)

Agreement is binary (1[o_hat == o]) for discrete outcomes such as a user reply
or an internet fact, and continuous (1 - min(1, |o_hat - o| / pe_epsilon)) for
continuous predictions such as PE_user / PE_world. Each weight is independent:
a wrong model does not degrade trust in the user and vice versa. Weights are
clipped to [theta_min, 1.0].
"""

__version__ = "1.0.0"
__description__ = "Per-query-type trust weights with discrete and continuous agreement"

import logging
from typing import TYPE_CHECKING

from homeostatic_core.errors import ConfigError

if TYPE_CHECKING:  # Импорт только для подсказок типов, чтобы не тянуть psycopg.
    from homeostatic_core.genome_registry import GenomeRegistry


# Логгер для модуля
logger = logging.getLogger(__name__)

# Типы запросов, для которых ведётся отдельный вес доверия (§8.5).
_QUERY_TYPES = ("user", "internet", "model", "self_probe")

# Соответствие ключей генома initial_* имени типа запроса.
_INITIAL_KEYS = {
    "user": "initial_user",
    "internet": "initial_internet",
    "model": "initial_model",
    "self_probe": "initial_self_probe",
}


class TrustScorer:
    """Веса доверия w^q по типу запроса (§8.5).

    ``_weights`` — словарь {тип запроса: вес}, а НЕ одно число: user, internet,
    model и self_probe обновляются независимо. Начальные веса берутся из генома
    (``tier_1.trust.initial_*``). ``beta`` — скорость EMA, ``theta_min`` — нижняя
    граница доверия, ``pe_epsilon`` — масштаб непрерывного согласия.
    """

    def __init__(self, genome: "GenomeRegistry") -> None:
        params = genome.get_trust_params()
        self._beta = float(params["beta_weight"])
        self._theta_min = float(params["theta_min"])
        self._epsilon = float(params["pe_epsilon"])
        if self._epsilon <= 0.0:
            raise ConfigError("tier_1.trust.pe_epsilon must be positive")
        # Отдельный вес на каждый тип запроса, начальные значения из генома.
        self._weights: dict[str, float] = {
            query_type: float(params[_INITIAL_KEYS[query_type]])
            for query_type in _QUERY_TYPES
        }

    def get(self, query_type: str) -> float:
        """Возвращает текущий вес доверия для типа запроса."""
        if query_type not in self._weights:
            raise ValueError(f"unknown query type: {query_type!r}")
        return self._weights[query_type]

    def weights(self) -> dict[str, float]:
        """Копия словаря весов (для журнала и тестов)."""
        return dict(self._weights)

    def agreement(self, predicted, observed, continuous: bool = False) -> float:
        """Согласие предсказания и факта в диапазоне [0, 1].

        - дискретное: 1.0 если ``predicted == observed``, иначе 0.0 (§8.5, 1[...]);
        - непрерывное: ``1 - min(1, |predicted - observed| / pe_epsilon)``.
        Непрерывная форма нужна, потому что PE_user/PE_world — непрерывные
        величины, а бинарный индикатор §8.5 для них вырожден.
        """
        if continuous:
            error = abs(float(predicted) - float(observed))
            return 1.0 - min(1.0, error / self._epsilon)
        return 1.0 if predicted == observed else 0.0

    def update(
        self,
        query_type: str,
        predicted,
        observed,
        continuous: bool = False,
    ) -> float:
        """Обновляет вес w^q по §8.5 и возвращает новое значение.

        Дискретные каналы (ответ пользователя, факт из интернета) обновляются
        бинарным индикатором; непрерывные (PE_user/PE_world) — непрерывным
        согласием с масштабом ``pe_epsilon``. Результат клипается в
        ``[theta_min, 1.0]``: доверие не падает ниже пола и не растёт выше 1.
        """
        if query_type not in self._weights:
            raise ValueError(f"unknown query type: {query_type!r}")
        target = self.agreement(predicted, observed, continuous=continuous)
        current = self._weights[query_type]
        updated = current + self._beta * (target - current)
        updated = min(1.0, max(self._theta_min, updated))
        self._weights[query_type] = updated
        logger.debug(
            "Trust %s updated: %.4f -> %.4f (agreement %.3f)",
            query_type,
            current,
            updated,
            target,
        )
        return updated


__all__ = ["TrustScorer"]
