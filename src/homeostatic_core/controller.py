"""
src/homeostatic_core/controller.py

Rule-based action controller over expected free energy (phase 0.9b).

RuleController is the first module that glues the whole loop together: it reads
the genome, the gain vector, the mode gate, the co-regulation manager, the trust
scorer and the shared HeuristicTransition, then picks one active action per
tick. It never invents motivation from a prompt; it minimises an expected free
energy over the allowed actions.

Per §8.1 the free energy F is a priority-weighted sum of setpoint band errors
plus a one-sided interoception term. Per §8.2 the expected free energy of an
action is:

    G(a) = F(h_next) - beta * g7 * dSigma(a) + lambda_c * C(a)
           - lambda_a * g6 * sep * 1[a == QUERY_USER]
           - lambda_pe * PE_world * 1[a in {CALL_MODEL, CALL_INTERNET}]

The last term is the phase 0.9b extension (recorded in §8.2): when the world
prediction error is high while the user model is good, actions that verify the
world win over asking the user again. The controller is epsilon-greedy with
epsilon = g7 (exploration_gain).

The prediction errors PE_user / PE_world are computed only from externally
supplied outcomes (principle #22): compute_prediction_errors never derives them
from h_t.
"""

__version__ = "1.6.0"
__description__ = "Precision-weighted argmin over expected free energy with PE-aware action preference, trust-scaled w_source, actual-source PE_world weighting, tau_confidence, per-variable support wiring and restart restore"

from collections import deque
import logging
import random
from typing import TYPE_CHECKING, Mapping, Optional

from homeostatic_core.gains import GainStats
from homeostatic_core.invariants import band_errors
from homeostatic_core.types import (
    ACTIVE_ACTIONS,
    Action,
    CoreAction,
    GainVector,
    Mode,
    PredictionError,
    StateVector,
)

if TYPE_CHECKING:  # Импорт только для подсказок типов, чтобы не тянуть psycopg.
    from homeostatic_core.coregulation import CoregulationManager
    from homeostatic_core.gains import GainSystem
    from homeostatic_core.genome_registry import GenomeRegistry
    from homeostatic_core.modes import ModeSystem
    from homeostatic_core.predictor import HeuristicTransition
    from homeostatic_core.trust_scorer import TrustScorer


# Логгер для модуля
logger = logging.getLogger(__name__)

# Группа приоритетов для интероцепции (группа A): односторонняя ρ.
_INTERO_WEIGHT_GROUP = "tier0_intero"
# Поле, у которого своя группа приоритета calibration (а не epistemic).
_CALIBRATION_FIELD = "kappa_calibration"

# Таблица стоимости действий C(a) для члена λ_c·C(a) в G(a) (§8.2).
# Упорядочена по возрастанию: WAIT — самое дешёвое. C(a) — это ВТОРИЧНЫЙ
# фактор (tiebreaker): главный драйвер выбора — член F(h_next). Значения малы
# намеренно: стоимость лишь разрешает ничьи между близкими по F действиями.
_ACTION_COST = {
    Action.WAIT: 0.0,
    Action.SELF_PROBE: 0.01,
    Action.SAFE_PROBE: 0.01,
    Action.QUERY_USER: 0.02,
    Action.CALL_INTERNET: 0.02,
    Action.CALL_MODEL: 0.05,
}

# Действия, которые «проверяют мир»: при высоком PE_world получают бонус
# (расширение §8.2, этап 0.9b). Обращение к модели или в сеть уточняет мир
# вместо того, чтобы снова спрашивать уже понятного пользователя.
_WORLD_CHECKING_ACTIONS = frozenset({Action.CALL_MODEL, Action.CALL_INTERNET})

# Поле группы C → ключ веса доверия источника (§8.1, §4.3): множитель w_source
# в члене F. kappa_calibration/chi_contradictions источника не имеют (×1.0).
_EPISTEMIC_SOURCE_CHANNEL = {
    "sigma_user": "user",
    "sigma_world": "model",
    "sigma_self": "self_probe",
    "sigma_meta": "self_probe",
}

# Окно усреднения δ⁺ = max(0, F_{t-1} − F_t) — положительного снижения
# свободной энергии (успех действия). 30 medium-тиков ≈ 1 мин — тот же горизонт,
# что используется для нормализации T_stable (min_dwell·10).
_DELTA_PLUS_WINDOW = 30


def _priority_group_for(field_name: str) -> str:
    """Группа приоритетов Tier 0 для поля ``h_t`` (§8.1).

    Группы StateVector отображаются на семь групп ``priority_weights``:

    - A → ``tier0_intero`` (обрабатывается отдельной односторонней ветвью);
    - B → ``resource``;
    - D → ``coregulation``;
    - E → ``proprioception``;
    - C → ``calibration`` для ``kappa_calibration``, иначе ``epistemic``.

    Группа ``exploration`` зарезервирована: в Фазе 0.9 у неё нет поля ``h_t``.
    """
    group = StateVector.group_of(field_name)
    if group == "A":
        return _INTERO_WEIGHT_GROUP
    if group == "B":
        return "resource"
    if group == "D":
        return "coregulation"
    if group == "E":
        return "proprioception"
    # Осталась группа C: калибровка вынесена в свою группу, прочее — epistemic.
    return "calibration" if field_name == _CALIBRATION_FIELD else "epistemic"


class RuleController:
    """Мотивационный контроллер: argmin ожидаемой свободной энергии (§8.2).

    ``genome`` — read-only геном (веса приоритетов, сетпоинты, коэффициенты).
    ``gains`` — GainSystem (источник текущего g_t и шага усилений).
    ``modes`` — ModeSystem (текущий режим и допустимые действия).
    ``coreg`` — CoregulationManager (ремонт контакта → override на QUERY_USER).
    ``trust`` — TrustScorer (веса для PE_user / PE_world, §8.9).
    ``heuristic`` — ОБЯЗАТЕЛЬНО тот же HeuristicTransition, что у щита
    (принцип #29); два разных экземпляра разошлись бы в предсказаниях.

    Состояние между вызовами: последние PE_user / PE_world (для PE-бонуса в
    G(a)) и прошлое значение F (для surprise в GainStats).
    """

    def __init__(
        self,
        genome: "GenomeRegistry",
        gains: "GainSystem",
        modes: "ModeSystem",
        coreg: "CoregulationManager",
        trust: "TrustScorer",
        heuristic: "HeuristicTransition",
    ) -> None:
        if heuristic is None:
            raise ValueError(
                "heuristic is required: the shield and the rule controller "
                "must share one HeuristicTransition (principle #29)"
            )
        self._genome = genome
        self._gains = gains
        self._modes = modes
        self._coreg = coreg
        self._trust = trust
        self._heuristic = heuristic

        params = genome.get_controller_params()
        self._lambda_cost = float(params["lambda_cost"])
        self._lambda_affiliation = float(params["lambda_affiliation"])
        self._beta_epistemic = float(params["beta_epistemic"])
        # λ_pe — расширение 0.9b (§8.2). Нет в старом геноме → бонус отключён (0.0).
        self._lambda_pe = float(params.get("lambda_pe", 0.0))
        self._tau_confidence = float(params["tau_confidence"])
        self._max_candidates = int(params["max_candidates"])
        self._min_dwell = int(genome.get_mode_params()["min_dwell_ticks"])
        self._setpoints = genome.get_setpoints()

        # Последние внешние ошибки (0 — «неизвестно»): входят в PE-бонус G(a).
        self._pe_user = 0.0
        self._pe_world = 0.0
        # Прошлое значение F — приближение F_hat до появления Predictor (Фаза 1).
        self._last_F = 0.0
        # Окно последних δ⁺ для положительного подкрепления ĝ² (§4.2):
        # среднее по окну подаётся в GainStats.avg_delta_plus.
        self._delta_plus_window: deque[float] = deque(maxlen=_DELTA_PLUS_WINDOW)

    # ------------------------------------------------------------------
    # Свойства (только чтение)
    # ------------------------------------------------------------------
    @property
    def heuristic(self) -> "HeuristicTransition":
        """Общий HeuristicTransition (принцип #29) — только чтение."""
        return self._heuristic

    @property
    def gains(self) -> "GainSystem":
        """GainSystem, общий с контуром усилений — только чтение."""
        return self._gains

    @property
    def coreg(self) -> "CoregulationManager":
        """CoregulationManager, общий с контуром — только чтение.

        Нужен medium-слою, чтобы взять пер-переменную интернализацию
        (``internalization_detail``) для metadata рестарта (§0.5). Управление
        ко-регуляцией остаётся в фасаде; здесь — только read-only доступ.
        """
        return self._coreg

    @property
    def modes(self) -> "ModeSystem":
        """ModeSystem — только чтение (для metadata.unresolved, §6)."""
        return self._modes

    # ------------------------------------------------------------------
    # Свободная энергия (§8.1)
    # ------------------------------------------------------------------
    def band_errors(self, h: StateVector) -> dict[str, float]:
        """Возвращает {имя сетпоинта: ρ_i(h_i)} через единый helper (§8.1).

        Считаются только поля, у которых ЕСТЬ сетпоинт в геноме
        (``genome.get_setpoints()``). ``coreg_internalization`` сетпоинта не
        имеет (монотонно ↑) и сюда не попадает; интеро-поля идут отдельной
        односторонней ветвью в ``compute_F``.
        """
        return band_errors(h, self._setpoints)

    def compute_F(
        self,
        h: StateVector,
        gains: GainVector,
        trust: Optional["TrustScorer"] = None,
    ) -> float:
        """Свободная энергия F_t (§8.1): приоритетно-взвешенная сумма ρ_i.

        Два независимых источника:

        - 13 интеро-полей (группа A): односторонняя ρ_i = 4·max(0, h−0.5)²,
          вес ``tier0_intero``;
        - все сетпоинты (группы B/C/D/E): ρ_i из ``band_errors``, вес группы
          (``resource`` / ``calibration`` / ``epistemic`` / ``coregulation`` /
          ``proprioception``).

        Производные поля (pe_user/pe_world/F_t/valence) и
        ``coreg_internalization`` в F не входят. Все члены умножаются на
        sensory_precision g1 (π_base = 1).

        ``trust`` — веса доверия источников w_source (§8.1, §4.3). При ``None``
        w_source = 1.0 (обратная совместимость 0.9b). При наличии trust
        эпистемические поля группы C взвешиваются по каналу источника
        (``_source_weight``). Так закрыто обещание «compute_F(h, gains, trust)
        с w_source для эпистемических полей».
        """
        g1 = gains.sensory_precision
        w_intero = self._genome.get_priority_weight(_INTERO_WEIGHT_GROUP)
        total = 0.0

        # 1) Интероцепция: односторонняя штрафная ρ только выше 0.5.
        for name in StateVector.field_names():
            if StateVector.group_of(name) != "A":
                continue
            value = getattr(h, name)
            if value > 0.5:
                total += w_intero * g1 * 4.0 * (value - 0.5) ** 2

        # 2) Сетпоинты: ρ из единственного источника правды band_errors.
        for name, rho in self.band_errors(h).items():
            if rho == 0.0:
                continue
            w_source = self._source_weight(name, trust)
            total += (
                self._genome.get_priority_weight(_priority_group_for(name))
                * g1
                * rho
                * w_source
            )

        return total

    def _source_weight(
        self, field_name: str, trust: Optional["TrustScorer"]
    ) -> float:
        """Вес источника w_source^{q(i)} для поля в F (§8.1, §4.3).

        Применяется ТОЛЬКО к эпистемическим полям группы C, у которых есть
        канал-источник доверия (см. ``_EPISTEMIC_SOURCE_CHANNEL``). Поля
        калибровки (``kappa_calibration``/``chi_contradictions``), групп A/B/D/E
        и любые поля при ``trust is None`` получают w_source = 1.0.
        """
        if trust is None:
            return 1.0
        if StateVector.group_of(field_name) != "C":
            return 1.0
        channel = _EPISTEMIC_SOURCE_CHANNEL.get(field_name)
        if channel is None:
            return 1.0
        return float(trust.get(channel))

    # ------------------------------------------------------------------
    # Раздельные ошибки предсказания (§0.8, §8.9) — только внешний референт
    # ------------------------------------------------------------------
    def compute_prediction_errors(
        self,
        h: StateVector,
        predicted: Mapping[str, float],
        actual_user: Optional[float],
        actual_world: Optional[float],
        world_source: str = "model",
    ) -> PredictionError:
        """Считает PE_user и PE_world из ВНЕШНИХ фактических исходов (§8.9).

        ``predicted`` — предсказанные исходы ``{"user": ô_user, "world": ô_world}``.
        ``actual_user`` / ``actual_world`` — фактические ответ ко-регулятора и
        результат среды/задачи, пришедшие снаружи (от main-srv, задачи,
        кросс-проверки). Формулы §8.9:

            PE_user  = |ô_user  − o_user | · w_user_trust
            PE_world = |ô_world − o_world| · w_world_trust

        ``world_source`` — фактический канал наблюдения мира ("internet" или
        "model"). Вес PE_world берётся как ``trust[world_source]``: при
        наблюдении из интернета — ``w^{internet}``, из модели — ``w^{model}``.
        Так ``trust["internet"]`` (и параметр ``initial_internet``) реально
        читается, а не остаётся write-only. Дефолт "model" — обратная
        совместимость и прямой вызов в тестах.

        ``actual_user`` / ``actual_world`` могут быть ``None``: это значит, что
        соответствующий канал в этом наблюдении НЕ наблюдался. Тогда ошибка
        канала не пересчитывается и НЕ сбрасывается — остаётся прежнее значение
        (``self._pe_user`` / ``self._pe_world``). Так каналы не «протекают» друг
        в друга (принцип #22, §0.8).

        ВАЖНО: ``h`` НЕ читается для PE. Внутри контура система не оценивает
        себя (принцип #22); ``h`` оставлен в сигнатуре для соответствия спеке и
        как reserved под будущее precision weighting (0.10b+). Результат
        заодно сохраняется в контроллере — он нужен PE-бонусу в G(a).
        """
        predicted_user = float(predicted["user"])
        predicted_world = float(predicted["world"])
        # actual = None означает «этот канал сейчас НЕ наблюдался»: ошибку не
        # пересчитываем и не сбрасываем в 0, а сохраняем предыдущее значение
        # канала (self._pe_user / self._pe_world). Так наблюдение за миром не
        # «протекает» в PE_user и наоборот — раздельные каналы §0.8/§8.9.
        if actual_user is not None:
            pe_user = abs(predicted_user - float(actual_user)) * self._trust.get("user")
        else:
            pe_user = self._pe_user
        if actual_world is not None:
            # Вес доверия мира берётся по ФАКТИЧЕСКОМУ источнику наблюдения
            # (internet/model), а не хардкодом "model": иначе trust["internet"]
            # (и параметр initial_internet) обновлялся бы, но никогда не читался.
            pe_world = (
                abs(predicted_world - float(actual_world))
                * self._trust.get(world_source)
            )
        else:
            pe_world = self._pe_world
        result = PredictionError(pe_user=pe_user, pe_world=pe_world)
        self.record_prediction_error(result)
        return result

    def record_prediction_error(self, pe: PredictionError) -> None:
        """Сохраняет последние PE_user / PE_world для PE-бонуса в G(a).

        Отдельный метод нужен, чтобы тесты и слой калибровки могли выставить
        ошибку БЕЗ пересчёта и без ``h`` (внешний референт остаётся снаружи).
        """
        self._pe_user = float(pe.pe_user)
        self._pe_world = float(pe.pe_world)

    # ------------------------------------------------------------------
    # Восстановление состояния (рестарт: продолжение контура, §0.5)
    # ------------------------------------------------------------------
    def restore(self, last_F: float) -> None:
        """Восстанавливает прошлую свободную энергию после рестарта (§0.5).

        ``_last_F`` используется как F_hat в шаге усилений (приближение до
        появления обучаемого Predictor, Фаза 1). Без восстановления первый тик
        после рестарта дал бы S_t = |F_t − 0| — «спайк бдительности» (полный F
        вместо разницы), подняв arousal_gain. Окно δ⁺ (``_delta_plus_window``)
        сознательно НЕ восстанавливается: это скользящая статистика, а
        непрерывность самого вектора g обеспечивает
        ``GainSystem(initial_gains=record.g)``.
        """
        self._last_F = float(last_F)
        logger.debug("RuleController restored: last_F=%.4f", self._last_F)

    # ------------------------------------------------------------------
    # Ожидаемая свободная энергия одного действия (§8.2 + расширение 0.9b)
    # ------------------------------------------------------------------
    def expected_free_energy(
        self, h: StateVector, action: Action, gains: GainVector
    ) -> float:
        """Возвращает G(a) — ожидаемую свободную энергию действия (§8.2).

        Формула:

            G(a) = F(h_next) − β·g7·ΔΣ(a) + λ_c·C(a)
                   − λ_a·g6·sep·𝟙[a=QUERY_USER]
                   − λ_pe·PE_world·𝟙[a∈{CALL_MODEL, CALL_INTERNET}]

        где ``h_next = heuristic.predict(h, a, genome, F=F_cur, support=...)``
        (F передаётся, чтобы высокий F корректно масштабировал накопление
        sleep_pressure под WAIT; support — пер-переменный regulatory_support §8.6,
        масштабирующий эффекты зондов на sigma_self/sigma_world),
        ``ΔΣ`` — снижение суммарной эпистемической неопределённости
        ``sigma_self + sigma_user + sigma_world``. Последний член — расширение
        0.9b: высокий PE_world при низком PE_user → бонус за действия,
        проверяющие мир, вместо повторного вопроса пользователю.
        """
        # Текущая F нужна и для ΔΣ-оценки, и как F-параметр predict (WAIT).
        # Передаём trust: эпистемические поля взвешиваются по источнику (§8.1).
        F_cur = self.compute_F(h, gains, self._trust)
        # Пер-переменный support (§8.6): predict масштабирует эффекты
        # self_probe/safe_probe (sigma_self) и call_model/call_internet
        # (sigma_world) на regulatory_support(variable), симметрично query_user.
        support = self._coreg.regulatory_support if self._coreg is not None else None
        h_next = self._heuristic.predict(
            h, action, self._genome, F=F_cur, support=support
        )

        sigma_before = h.sigma_self + h.sigma_user + h.sigma_world
        sigma_after = h_next.sigma_self + h_next.sigma_user + h_next.sigma_world
        delta_sigma = sigma_before - sigma_after  # > 0 — неопределённость упала

        g7 = gains.exploration_gain
        value = self.compute_F(h_next, gains, self._trust)
        value -= self._beta_epistemic * g7 * delta_sigma
        value += self._lambda_cost * _ACTION_COST.get(action, 0.0)

        if action == Action.QUERY_USER:
            value -= (
                self._lambda_affiliation * gains.affiliation_gain * h.coreg_separation
            )
        if action in _WORLD_CHECKING_ACTIONS:
            value -= self._lambda_pe * self._pe_world

        return value

    # ------------------------------------------------------------------
    # Выбор действия: ε-greedy argmin G(a) (§8.2, §4.3)
    # ------------------------------------------------------------------
    def choose(
        self,
        h: StateVector,
        gains: GainVector,
        mode: Mode,
        candidates: Optional[set[Action]] = None,
    ) -> CoreAction:
        """Выбирает одно действие из кандидатов режима (§8.2).

        Логика по порядку:

        1. Кандидаты — из ``modes.allowed_actions(mode)`` (или явный набор).
           Набор всегда пересекается с ``ACTIVE_ACTIONS``: REFUSE зарезервирован
           за щитом и НИКОГДА не становится кандидатом (не перебираем ``Action``).
        2. Repair-override: если ``coreg.needs_repair(h)`` и QUERY_USER доступен
           — возвращаем действие починки контакта (без каналов needs_repair=False).
        3. ε-greedy: с вероятностью ``gains.exploration_gain`` (g7) — случайное
           действие из кандидатов (чистое исследование, §4.3).
        4. Иначе — ``argmin G(a)`` по ``expected_free_energy`` (сортировка
           кандидатов делает выбор детерминированным при равных G).
        """
        raw = self._modes.allowed_actions(mode) if candidates is None else set(candidates)
        # REFUSE и любые неактивные действия отсекаются здесь, до predict/G.
        ordered = sorted(
            (action for action in raw if action in ACTIVE_ACTIONS),
            key=lambda action: action.value,
        )
        if not ordered:
            # Защита от пустого набора (по §6 его быть не должно): безопасный WAIT.
            logger.warning("empty candidate set for mode %s, forcing WAIT", mode)
            return self._make_core_action(Action.WAIT, 0.0, "empty candidate set")

        # Ремонт контакта: реально отделённый caregiver важнее выбора по G(a).
        if (
            self._coreg is not None
            and self._coreg.needs_repair(h)
            and Action.QUERY_USER in ordered
        ):
            logger.debug("repair override: separation high, querying caregiver")
            return self._coreg.repair_action()

        # ε-greedy: исследование с вероятностью g7 (в PROTECTION/STABILITY g7≈0).
        if random.random() < gains.exploration_gain:
            action = random.choice(ordered)
            logger.debug("epsilon-greedy exploration picked %s", action)
            return CoreAction(
                action_type=action,
                parameters={},
                confidence=0.3,
                reasoning="epsilon-greedy exploration",
                source="controller",
                # Помечаем чистое ε-исследование: флаг уйдёт в метаданные
                # журнала версий (was_explore) и в будущий training_log.
                was_explore=True,
            )

        # Жадный выбор: минимальная ожидаемая свободная энергия.
        best_action = ordered[0]
        best_value = self.expected_free_energy(h, best_action, gains)
        for action in ordered[1:]:
            value = self.expected_free_energy(h, action, gains)
            if value < best_value:
                best_value = value
                best_action = action
        logger.debug(
            "greedy choice %s with G=%.4f over %s candidates",
            best_action,
            best_value,
            len(ordered),
        )
        return self._make_core_action(
            best_action,
            best_value,
            f"argmin G={best_value:.4f} over {len(ordered)} candidates",
        )

    # ------------------------------------------------------------------
    # Один тик контура
    # ------------------------------------------------------------------
    def tick(self, h: StateVector) -> tuple[CoreAction, GainVector, Mode, float]:
        """Один тик: режим → F → действие → шаг усилений (§6, §8.1–§8.2).

        Возвращает ``(CoreAction, GainVector, Mode, F_t)``. Порядок:

        1. нарушения Tier 0 и текущий g_t;
        2. режим из ``modes.evaluate`` (гистерезис внутри ModeSystem);
        3. F текущего состояния ``compute_F``;
        4. действие ``choose`` в этом режиме;
        5. шаг усилений ``gains.step`` — F_hat здесь приближён прошлым F
           (``self._last_F``): точный Predictor появится в Фазе 1. Перед шагом
           считается δ⁺ = max(0, F_prev − F_t), его среднее по окну идёт в
           ``GainStats.avg_delta_plus`` (положительное подкрепление ĝ²).
        """
        g_cur = self._gains.get_all()
        violations = self._genome.check_invariants(h)
        mode = self._modes.evaluate(h, g_cur, violations)
        free_energy = self.compute_F(h, g_cur, self._trust)
        action = self.choose(h, g_cur, mode)

        # T_stable — нормализованное число тиков без смены режима (как в GainSystem).
        denom = max(1, self._min_dwell * 10)
        t_stable = min(1.0, self._modes.ticks_in_current / denom)
        # δ⁺ = max(0, F_{t-1} − F_t): положительное снижение свободной энергии —
        # признак успеха действия (аналог дофаминового подкрепления §4.2). Считаем
        # ДО обновления _last_F, чтобы он оставался F_{t-1}. Среднее по окну
        # подаём в ĝ²: успех РАСТИТ action_precision, угроза — снижает (b3·g5).
        delta_plus = max(0.0, self._last_F - free_energy)
        self._delta_plus_window.append(delta_plus)
        avg_delta_plus = sum(self._delta_plus_window) / len(self._delta_plus_window)
        # r_policy (b2) остаётся заглушкой 0.0 до контроллера политик (Фаза 1).
        stats = GainStats(
            t_stable=t_stable, avg_delta_plus=avg_delta_plus, r_policy=0.0
        )
        # F_hat = прошлое F — приближение до появления trainable Predictor.
        g_next = self._gains.step(h, free_energy, self._last_F, stats)
        self._last_F = free_energy
        return action, g_next, mode, free_energy

    # ------------------------------------------------------------------
    # Вспомогательное: сборка CoreAction
    # ------------------------------------------------------------------
    def _make_core_action(
        self, action: Action, g_value: float, reasoning: str
    ) -> CoreAction:
        """Собирает ``CoreAction`` с уверенностью из значения G.

        Уверенность = 1/(1 + τ_confidence·G) клипнутая в [0.05, 0.95]: меньше G
        значит действие заметно выгоднее → выше уверенность. τ_confidence живёт
        в ``tier_1.controller.tau_confidence`` (§10.2) и задаёт, насколько быстро
        уверенность падает с ростом ожидаемой свободной энергии (было мёртвое
        поле — теперь потребляется). Параметры пустые — контроллер только
        выбирает тип действия, детали исполняет слой.
        """
        g = max(0.0, float(g_value))
        confidence = 1.0 / (1.0 + self._tau_confidence * g)
        confidence = min(0.95, max(0.05, confidence))
        return CoreAction(
            action_type=action,
            parameters={},
            confidence=confidence,
            reasoning=reasoning,
            source="controller",
        )


__all__ = ["RuleController"]
