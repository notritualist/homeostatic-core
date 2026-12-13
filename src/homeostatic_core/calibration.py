"""
src/homeostatic_core/calibration.py

Separate calibration of the PE_user and PE_world channels (phase 0.9b).

The tracker keeps two independent exponentially-smoothed prediction-error
channels exactly as §0.8 / §8.9 require: PE_user is calibrated against the
co-regulator (the user) and PE_world against the task / fact / cross-check.
The two channels never mix: updating the user channel leaves the world channel
untouched and vice versa.

Principle #22 (split): the loop does not score itself from its own state.
Calibration therefore accepts the prediction error from the OUTSIDE via
record_pe_user(pe) / record_pe_world(pe); it has no method that derives an
error from h_t. get_predictive_goal_errors(h) only reads the current values of
the four predictive-goal target variables (sigma_world, sigma_self,
chi_contradictions, kappa_calibration) for reporting — it is a read-out, not a
self-computed error.
"""

__version__ = "1.0.0"
__description__ = "Separate user/world prediction-error calibration against external referents"

import logging
from typing import TYPE_CHECKING

from homeostatic_core.errors import ConfigError
from homeostatic_core.types import StateVector

if TYPE_CHECKING:  # Импорт только для подсказок типов, чтобы не тянуть psycopg.
    from homeostatic_core.genome_registry import GenomeRegistry


# Логгер для модуля
logger = logging.getLogger(__name__)


class CalibrationTracker:
    """Раздельная калибровка по PE_user и PE_world (этап 0.9b, §0.8).

    Хранит ДВА независимых EMA-канала:

    - ``_pe_user_ema`` — сглаженная ошибка предсказания поведения пользователя;
    - ``_pe_world_ema`` — сглаженная ошибка предсказания среды/задачи.

    EMA обновляется только внешним значением PE:
    ``ema ← ema + smoothing · (pe − ema)``. Коэффициенты сглаживания
    (``pe_user_smoothing`` / ``pe_world_smoothing``) и окно калибровки
    (``pe_calibration_window``) читаются из генома (``tier_1.prediction_error``).

    Внутри контура система НЕ оценивает себя (принцип #22 расщеплённый):
    снаружи ошибка обязательна через внешний референт. Поэтому у трекера нет
    метода, который вычислял бы PE из ``h_t``.
    """

    def __init__(self, genome: "GenomeRegistry") -> None:
        params = genome.get_pe_params()
        self._user_smoothing = float(params["pe_user_smoothing"])
        self._world_smoothing = float(params["pe_world_smoothing"])
        self._window = int(params["pe_calibration_window"])
        # Коэффициенты EMA обязаны быть в (0, 1]: иначе канал либо «залипает», либо
        # прыгает к последнему наблюдению. Это дефект генома, а не состояния контура.
        if not (0.0 < self._user_smoothing <= 1.0):
            raise ConfigError("tier_1.prediction_error.pe_user_smoothing must be in (0, 1]")
        if not (0.0 < self._world_smoothing <= 1.0):
            raise ConfigError("tier_1.prediction_error.pe_world_smoothing must be in (0, 1]")

        # Четыре предсказательные цели с внешними референтами (§8.10):
        # имя цели → имя целевой переменной в StateVector.
        self._goals = [
            (goal.name, goal.target_variable) for goal in genome.get_predictive_goals()
        ]

        # Два независимых канала стартуют с нуля: калибровка ещё не накоплена.
        self._pe_user_ema = 0.0
        self._pe_world_ema = 0.0

    # ------------------------------------------------------------------
    # Вход PE извне (единственный путь, по которому приходит ошибка)
    # ------------------------------------------------------------------
    def record_pe_user(self, pe: float) -> None:
        """Записывает внешнюю ошибку предсказания пользователя (PE_user).

        Принимает ТОЛЬКО числовое значение PE: никаких ``h``/``predicted``.
        Это и есть требование внешнего референта (§0.8): ошибку считает
        вызывающий код по фактическому ответу пользователя, а не сам трекер.
        """
        value = float(pe)
        self._pe_user_ema += self._user_smoothing * (value - self._pe_user_ema)
        logger.debug("PE_user recorded: %.4f -> ema %.4f", value, self._pe_user_ema)

    def record_pe_world(self, pe: float) -> None:
        """Записывает внешнюю ошибку предсказания среды/задачи (PE_world).

        Канал world полностью независим от user: обновление здесь не меняет
        ``_pe_user_ema`` (тест ``test_pe_channels_independent``). Ошибка
        считается снаружи — по результату задачи, факту или кросс-проверке.
        """
        value = float(pe)
        self._pe_world_ema += self._world_smoothing * (value - self._pe_world_ema)
        logger.debug("PE_world recorded: %.4f -> ema %.4f", value, self._pe_world_ema)

    # ------------------------------------------------------------------
    # Чтение состояния калибровки
    # ------------------------------------------------------------------
    def get_calibration_error_user(self) -> float:
        """Возвращает текущую сглаженную ошибку калибровки канала user."""
        return self._pe_user_ema

    def get_calibration_error_world(self) -> float:
        """Возвращает текущую сглаженную ошибку калибровки канала world."""
        return self._pe_world_ema

    def is_calibrated_user(self, threshold: float) -> bool:
        """True, если ошибка канала user не превышает порог ``threshold``.

        Меньшая ошибка = лучше откалиброван канал (уверенность совпадает
        с точностью предсказаний о пользователе).
        """
        return self._pe_user_ema <= float(threshold)

    def is_calibrated_world(self, threshold: float) -> bool:
        """True, если ошибка канала world не превышает порог ``threshold``."""
        return self._pe_world_ema <= float(threshold)

    def get_predictive_goal_errors(self, h: StateVector) -> dict[str, float]:
        """Возвращает текущие значения целевых переменных четырёх целей (§8.10).

        Это read-out состояния, а НЕ вычисление ошибки: значения берутся прямо
        из ``h_t`` для отчёта/лога. Калибровка PE по-прежнему приходит только
        снаружи через ``record_pe_*``. ``h`` обязателен: цели живут в векторе
        состояния (группа C), а у трекера своего состояния ``h`` нет.

        Возвращает словарь вида (имена и переменные — из генома):
        ``{"world_model_accuracy": h.sigma_world, ...}``.
        """
        result: dict[str, float] = {}
        for name, target_variable in self._goals:
            try:
                result[name] = float(getattr(h, target_variable))
            except AttributeError as exc:
                raise ConfigError(
                    f"predictive goal {name!r} references unknown StateVector "
                    f"field {target_variable!r}"
                ) from exc
        return result

    # ------------------------------------------------------------------
    # Сброс
    # ------------------------------------------------------------------
    def reset(self) -> None:
        """Обнуляет оба канала калибровки (например, при новой артефакт-версии)."""
        self._pe_user_ema = 0.0
        self._pe_world_ema = 0.0
        logger.debug("Calibration tracker reset")


__all__ = ["CalibrationTracker"]
