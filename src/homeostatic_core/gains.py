"""
src/homeostatic_core/gains.py

Gain system: the seven modulation parameters g_t of the loop (phase 0.7).

GainSystem turns the current state h_t and the free-energy values (F_t, F_hat)
into seven gain targets per §4.2, moves the stored g_t towards those targets
with per-gain time constants tau, clips every gain to its genome bounds, and
exposes the application points of §4.3 (observation weight, action threshold,
learning rate, fast interval, dwell, epsilon, twitch count, trusted weight).

The seven gains are operational numbers, not emotions. Biological analogues
appear only in Russian comments (name rule §0.4). The system is stateful: it
keeps g_t between ticks, exactly like the loop it modulates.

Statistics that cannot be derived inside the gain system (T_stable from
ModeSystem, avg_delta_plus and R_policy from the controller) are passed in as
GainStats. Surprise S_t, expected uncertainty avg_sigma and band error E_band
are computed here from h, F_t, F_hat and the genome. R_policy stays a 0.0 stub
until the policy controller (Phase 1); avg_delta_plus is real (δ⁺ history).
"""

__version__ = "1.0.0"
__description__ = "Seven-gain modulation system (targets, step, application points)"

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Optional

from homeostatic_core.invariants import band_errors
from homeostatic_core.types import GainVector, Mode

if TYPE_CHECKING:  # Импорт только для подсказок типов, чтобы не тянуть psycopg.
    from homeostatic_core.genome_registry import GenomeRegistry
    from homeostatic_core.types import StateVector


# Логгер для модуля
logger = logging.getLogger(__name__)

# Порог arousal_gain, выше которого learning rate удваивается (§4.3).
_AROUSAL_LR_DOUBLING_THRESHOLD = 0.7


@dataclass
class GainStats:
    """Подготовленная статистика тика для compute_targets (§4.2).

    Три величины невозможно вычислить внутри GainSystem из одного h:

    - ``t_stable`` — нормализованное (0..1) число тиков без смены режима.
      Сырое значение отдаёт ``ModeSystem.ticks_in_current`` (целое), а
      вызывающий нормализует его как
      ``min(1.0, ticks_in_current / (min_dwell_ticks * 10))``. На 0.7 это
      окно 30 тиков (~1 мин medium-тиков). Храним уже нормализованную
      величину: сырой счётчик насыщал бы inhibition_gain за 3 тика;
    - ``avg_delta_plus`` — среднее по окну положительное снижение свободной
      энергии δ⁺ = max(0, F_{t-1} − F_t): признак успеха действия. Считает
      контроллер (RuleController.tick) из истории F и передаёт сюда;
    - ``r_policy`` — награда политик. Заглушка до Фазы 1 (контроллер политик).

    Surprise S_t, avg_sigma и E_band считаются внутри compute_targets,
    поэтому в GainStats их нет.
    """

    t_stable: float = 0.0
    avg_delta_plus: float = 0.0
    r_policy: float = 0.0


class GainSystem:
    """Семь усилений g_t: цели, шаг и точки применения (§4.2–§4.3).

    ``genome`` — загруженный read-only реестр (GenomeRegistry). Из него берутся
    коэффициенты формул (get_gain_coefficients), границы и tau (get_gain_specs),
    а также полосы сетпоинтов для E_band (get_setpoints).

    ``initial_gains`` — необязательный стартовый вектор. По умолчанию g_t
    собирается из ``init``-значений генома (они совпадают с дефолтами
    GainVector). Параметр нужен тестам (задать конкретные g5/g6) и будущему
    восстановлению состояния из журнала. Сигнатура ``GainSystem(genome)``
    сохраняется.
    """

    def __init__(
        self,
        genome: "GenomeRegistry",
        initial_gains: Optional[GainVector] = None,
    ) -> None:
        self._genome = genome
        # Коэффициенты формул по каждому из семи усилений.
        self._coefs: dict[str, dict[str, float]] = {
            name: genome.get_gain_coefficients(name)
            for name in GainVector.field_names()
        }
        # Границы и tau по каждому усилению (нужны step).
        self._specs = genome.get_gain_specs()
        # Полосы сетпоинтов — для E_band в exploration_gain.
        self._setpoints = genome.get_setpoints()
        # Текущий вектор усилений g_t.
        if initial_gains is not None:
            self._g = GainVector(**initial_gains.to_dict())
        else:
            self._g = GainVector(
                **{name: spec.init for name, spec in self._specs.items()}
            )
        # Последние вычисленные цели (для log).
        self._last_targets: Optional[GainVector] = None

    # ------------------------------------------------------------------
    # Цели и шаг
    # ------------------------------------------------------------------
    def compute_targets(
        self,
        h: "StateVector",
        F_t: float,
        F_hat: float,
        stats: GainStats,
    ) -> GainVector:
        """Возвращает вектор целей ĝ_t по формулам §4.2 (сырые, без клипа).

        Внутри клипается только intero-член ĝ⁵ в [0,1] и сам ĝ⁵ в [0,1]
        (как требует блок этапа 0.7). Остальные цели — сырые: клип к границам
        делает step(), а не compute_targets.

        ВАЖНО: g1 и g2 содержат явный ``+1`` (это легко потерять!), g3–g7 —
        без него. Без ``+1`` в g2 при g5=0 target стал бы 0 и система
        перестала бы действовать в спокойном режиме.
        """
        # S_t — неожиданность: насколько факт F_t разошёлся с прогнозом F_hat.
        surprise = abs(float(F_t) - float(F_hat))
        # Σ̄ — средняя ожидаемая неопределённость по трём сигмам.
        avg_sigma = (h.sigma_self + h.sigma_user + h.sigma_world) / 3.0
        # E_band — суммарное отклонение от всех полос (§8.1), единый helper.
        band = sum(band_errors(h, self._setpoints).values())

        # Текущие значения усилений (входят в правые части формул).
        g5_cur = self._g.threat_gain
        g6_cur = self._g.affiliation_gain
        g3_cur = self._g.arousal_gain

        # --- g1: сенсорная точность. +1 обязателен. ---
        c1 = self._coefs["sensory_precision"]
        target_sensory = 1.0 + c1["a1"] * avg_sigma - c1["a2"] * surprise

        # --- g2: точность действия / готовность. +1 обязателен. ---
        c2 = self._coefs["action_precision"]
        target_action = (
            1.0
            + c2["b1"] * stats.avg_delta_plus
            + c2["b2"] * stats.r_policy
            - c2["b3"] * g5_cur
        )

        # --- g3: бдительность (реакция на неожиданность). Без +1. ---
        c3 = self._coefs["arousal_gain"]
        target_arousal = c3["c1"] * min(1.0, surprise / c3["S_ref"])

        # --- g4: терпение (торможение переключений). Без +1. ---
        c4 = self._coefs["inhibition_gain"]
        target_inhibition = c4["d1"] * (1.0 - g3_cur) + c4["d2"] * stats.t_stable

        # --- g5: тоническая защита. Без +1, внутри двойной clip. ---
        c5 = self._coefs["threat_gain"]
        knee = c5["threat_knee"]
        max_intero = h.max_intero()
        # Опасность по интероцепции: 0 при max_intero<=knee, 1 при max_intero>=1.
        intero_danger = (max_intero - knee) / (1.0 - knee)
        intero_danger = min(1.0, max(0.0, intero_danger))
        target_threat = (
            c5["e1"] * intero_danger
            + c5["e2"] * (1.0 - h.viability_margin)
            + c5["e3"] * h.coreg_separation * (1.0 - g6_cur)
        )
        # Блок 0.7 требует clip(0,1) для g5_target.
        target_threat = min(1.0, max(0.0, target_threat))

        # --- g6: привязанность (вес доверенного канала). Без +1. ---
        # breach живёт в trust: on_breach уменьшает coreg_trust, поэтому отдельный
        # множитель (1 - breach) не нужен (§4.2, уточнение этапа 0.8).
        c6 = self._coefs["affiliation_gain"]
        target_affiliation = c6["f1"] * h.coreg_trust * h.coreg_proximity

        # --- g7: игра / вариативность. Без +1. ---
        # 𝟙[g5 < threat_gate]: при высокой защите вариативность подавляется.
        c7 = self._coefs["exploration_gain"]
        gate = 1.0 if g5_cur < c7["threat_gate"] else 0.0
        target_exploration = c7["h1"] * (1.0 - g5_cur) * (1.0 - band) * gate

        return GainVector(
            sensory_precision=target_sensory,
            action_precision=target_action,
            arousal_gain=target_arousal,
            inhibition_gain=target_inhibition,
            threat_gain=target_threat,
            affiliation_gain=target_affiliation,
            exploration_gain=target_exploration,
        )

    def step(
        self,
        h: "StateVector",
        F_t: float,
        F_hat: float,
        stats: GainStats,
    ) -> GainVector:
        """Один шаг обновления: g_next = clip(g + (ĝ − g)/τ, [min, max]).

        Возвращает НОВЫЙ вектор усилений; внутреннее состояние сдвигается.
        Клип к границам генома применяется здесь — поэтому именно результат
        step() гарантированно лежит в [min, max], а не сырые цели.
        """
        targets = self.compute_targets(h, F_t, F_hat, stats)
        updated: dict[str, float] = {}
        for name in GainVector.field_names():
            spec = self._specs[name]
            current = getattr(self._g, name)
            target = getattr(targets, name)
            value = current + (target - current) / spec.tau
            updated[name] = min(max(value, spec.min_val), spec.max_val)
        self._g = GainVector(**updated)
        self._last_targets = targets
        return GainVector(**self._g.to_dict())

    # ------------------------------------------------------------------
    # Точки применения усилений (§4.3)
    # ------------------------------------------------------------------
    def apply_to_observation(self, alpha0: float, w_source: float) -> float:
        """α_eff = α_0 · g1 · w_source — вес входящих наблюдений (§4.3)."""
        return alpha0 * self._g.sensory_precision * w_source

    def apply_to_action_threshold(self, theta0: float) -> float:
        """θ_act = θ_0 / g2 — порог действия (§4.3).

        Именно ДЕЛЕНИЕ: выше action_precision → ниже порог → система
        склоннее действовать. Умножение здесь перевернуло бы смысл.
        """
        return theta0 / self._g.action_precision

    def apply_to_learning_rate(self, eta0: float) -> float:
        """η = η_0 · g2, при g3 > 0.7 удваивается (§4.3).

        Два независимых входа: action_precision (g2) и фазическая
        бдительность (g3). На частоту fast-тика arousal_gain не влияет.
        """
        eta = eta0 * self._g.action_precision
        if self._g.arousal_gain > _AROUSAL_LR_DOUBLING_THRESHOLD:
            eta *= 2.0
        return eta

    def get_fast_interval(self, base_ms: float, mode_multiplier: float) -> float:
        """fast_interval = base_ms / mode_multiplier (§6, §4.3).

        Только деление на множитель режима. arousal_gain на частоту НЕ влияет.
        """
        return base_ms / mode_multiplier

    def get_dwell_ticks(self) -> int:
        """dwell = 1 + floor(10 · g4) — гистерезис от inhibition_gain (§4.3).

        На 0.7 ModeSystem использует фиксированный min_dwell_ticks из генома;
        этот метод реализован по §4.3, но к выбору режима пока не подключён
        (модуляция dwell через g4 — кандидат на 0.9+).
        """
        return 1 + int(10.0 * self._g.inhibition_gain)

    def get_epsilon(self) -> float:
        """ε = g7 — доля случайного выбора (§4.3)."""
        return self._g.exploration_gain

    def get_twitch_count(self, base: int) -> int:
        """n_twitch = floor(base · g7) — число twitches на цикл сна (§4.3)."""
        return int(base * self._g.exploration_gain)

    def get_trusted_weight_bonus(self) -> float:
        """w_trusted · (1 + g6) — бонус веса доверенного канала (§4.3)."""
        return 1.0 + self._g.affiliation_gain

    def get_all(self) -> GainVector:
        """Возвращает копию текущего вектора усилений g_t."""
        return GainVector(**self._g.to_dict())

    # ------------------------------------------------------------------
    # Журнал (тонкий метод, тесты идут без БД)
    # ------------------------------------------------------------------
    def log(self, db, tick: int, mode) -> None:
        """Пишет текущие g_t и последние цели в hc_gain_log (V006).

        Тонкий метод без бизнес-логики: тесты gains идут без БД. ``db`` —
        CoreDBManager. ``mode`` — Mode (или строка). psycopg импортируется
        локально, чтобы модуль грузился без драйвера БД.
        """
        from psycopg.types.json import Jsonb  # локально: модуль без psycopg на импорте

        target = self._last_targets if self._last_targets is not None else self._g
        mode_value = mode.value if isinstance(mode, Mode) else str(mode)
        with db.connect() as conn:
            conn.execute(
                """
                INSERT INTO homeostatic_core.hc_gain_log (tick, gains, targets, mode)
                VALUES (%s, %s, %s, %s)
                """,
                (tick, Jsonb(self._g.to_dict()), Jsonb(target.to_dict()), mode_value),
            )
