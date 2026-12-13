"""
tests/unit/test_endogenous.py

Unit tests for the Phase 0.10a endogenous activity, DB-free.

14 tests cover the §8.8 sleep_pressure arithmetic (accumulation, saturation
cap, relief and the PROTECTION balance), micro vs full sleep dispatch, replay
ordering by the §5 priority, twitch counting and the completeness of the
SleepReport. Additional tests cover the four §8.8 sleep triggers through the
pure predicates full_sleep_due / micro_sleep_due. The StateStore is replaced by
a lightweight in-memory mock, so no database is needed.
"""

from typing import TYPE_CHECKING, cast

import pytest

from homeostatic_core.endogenous import EndogenousActivity
from homeostatic_core.genome_registry import GenomeRegistry
from homeostatic_core.types import Mode, Valence, ValenceLabel

if TYPE_CHECKING:  # Тип StateStore нужен только Pylance; в рантайме используется мок.
    from homeostatic_core.state_store import StateStore


@pytest.fixture(scope="module")
def genome():
    """Геном ядра из YAML (без живой БД)."""
    registry = GenomeRegistry()
    registry.load_yaml()
    return registry


class _MockRecord:
    """Минимальная запись истории: только ``tick`` и ``valence``.

    ``_replay`` читает именно эти два поля, поэтому мок повторяет только их
    (полноценный StateRecord здесь не нужен и тянул бы psycopg).
    """

    def __init__(self, tick: int, scalar: float) -> None:
        self.tick = tick
        if scalar > 0:
            label = ValenceLabel.POSITIVE
        elif scalar < 0:
            label = ValenceLabel.NEGATIVE
        else:
            label = ValenceLabel.NEUTRAL
        self.valence = Valence(scalar=scalar, label=label)


class _MockStore:
    """Мок StateStore: отдаёт заранее заданную историю через ``history(limit)``."""

    def __init__(self, records) -> None:
        self._records = list(records)

    def history(self, limit: int = 100):
        return list(self._records)[:limit]


def _make_records(count: int):
    """``count`` записей с чередующейся валентностью и растущим tick (1..count)."""
    records = []
    for index in range(count):
        scalar = 1.0 if index % 2 == 0 else -1.0
        records.append(_MockRecord(tick=index + 1, scalar=scalar))
    return records


def _activity(genome, records=()):
    """Собирает EndogenousActivity поверх мока истории.

    ``_MockStore`` структурно заменяет ``StateStore`` (нужен только
    ``history(limit)``). ``cast`` в рантайме — no-op, он лишь приводит тип
    для Pylance, чтобы редактор не подсвечивал мок как ошибку аргумента.
    """
    return EndogenousActivity(genome, cast("StateStore", _MockStore(list(records))))


def test_sleep_pressure_bounded_in_protection(genome):
    """В PROTECTION micro-разгрузка перекрывает накопление → sp ограничен.

    4 полных цикла по 500 тиков (micro_sleep_interval_ticks) с F=64 (насыщается
    до 2.5) и разгрузкой 20 эпизодов. При корректном kappa_relief=0.0075 sp
    падает; при опечатке 0.00075 net положительный и sp уходит к 1.0 — оба
    ассерта падают.
    """
    params = genome.get_endogenous_params()
    interval = int(params["micro_sleep_interval_ticks"])  # 500
    batch = int(params["micro_sleep_batch"])              # 20
    act = _activity(genome)

    sp = 0.6
    for _ in range(4):
        for _ in range(interval):
            sp = act.update_sleep_pressure(sp, 64.0, 0.0, 0)
        sp = act.update_sleep_pressure(sp, 64.0, 0.0, batch)

    assert sp < 0.6      # net отрицательный: разгрузка сильнее накопления
    assert sp <= 0.75    # не выходит в «депрессивный аттрактор»


def test_sleep_pressure_accumulates_in_stability(genome):
    """В STABILITY (без разгрузки) sp накапливается: F=0.5 → +0.045 за 500 тиков."""
    act = _activity(genome)
    sp = 0.0
    for _ in range(500):
        sp = act.update_sleep_pressure(sp, 0.5, 0.0, 0)
    assert sp == pytest.approx(0.045, abs=1e-6)
    assert sp > 0.0


def test_micro_sleep_no_twitches(genome):
    """Micro-sleep в PROTECTION не генерирует twitches."""
    act = _activity(genome, _make_records(100))
    report = act.sleep_cycle(Mode.PROTECTION)
    assert report.twitches == 0
    assert report.mode == Mode.PROTECTION


def test_micro_sleep_replays(genome):
    """Micro-sleep воспроизводит ровно micro_sleep_batch (20) событий."""
    act = _activity(genome, _make_records(100))
    report = act.sleep_cycle(Mode.PROTECTION)
    assert report.replayed == 20
    assert isinstance(report.replayed, int)


def test_full_sleep_has_twitches(genome):
    """Full sleep в STABILITY генерирует хотя бы один twitch и mode=STABILITY."""
    act = _activity(genome, _make_records(100))
    report = act.sleep_cycle(Mode.STABILITY)
    assert report.twitches >= 1
    assert report.mode == Mode.STABILITY


def test_full_sleep_blocked_in_protection(genome):
    """sleep_cycle(PROTECTION) идёт в micro (mode=PROTECTION, twitches=0)."""
    act = _activity(genome, _make_records(100))
    report = act.sleep_cycle(Mode.PROTECTION)
    assert report.mode == Mode.PROTECTION      # не STABILITY → _full_sleep не вызван
    assert report.twitches == 0


def test_update_sleep_pressure_formula(genome):
    """Точная формула §8.8: накопление, разгрузка и клип в [0, 1]."""
    params = genome.get_endogenous_params()
    k_accum = float(params["kappa_accum"])
    k_relief = float(params["kappa_relief_per_episode"])
    act = _activity(genome)

    # Накопление: sp=0, F=1.0, S=0.5, n=0 → k_accum·(1+1.0+0.5)
    got = act.update_sleep_pressure(0.0, 1.0, 0.5, 0)
    assert got == pytest.approx(k_accum * 2.5)

    # Разгрузка: sp=0.5, F=0, S=0, n=20 → 0.5 + k_accum·(1+0+0) − k_relief·20
    got2 = act.update_sleep_pressure(0.5, 0.0, 0.0, 20)
    assert got2 == pytest.approx(0.5 + k_accum * 1.0 - k_relief * 20)

    # Клип сверху и снизу.
    assert act.update_sleep_pressure(0.99, 2.5, 0.0, 0) <= 1.0
    assert act.update_sleep_pressure(0.0, 0.0, 0.0, 20) == 0.0


def test_f_saturation_caps_accumulation(genome):
    """f_saturation насыщает F: F=10 даёт cap 2.5, а не ×11."""
    params = genome.get_endogenous_params()
    k_accum = float(params["kappa_accum"])
    f_sat = float(params["f_saturation"])
    act = _activity(genome)

    got = act.update_sleep_pressure(0.0, 10.0, 0.0, 0)
    assert got == pytest.approx(0.00021)
    assert got == pytest.approx(k_accum * (1.0 + f_sat))
    assert got != pytest.approx(k_accum * 11.0)


# ----------------------------------------------------------------------
# Триггеры сна §8.8: мёртвые параметры должны реально влиять на решение
# ----------------------------------------------------------------------
def test_full_sleep_due_by_trigger(genome):
    """Full sleep наступает ровно на sleep_pressure_trigger (0.55)."""
    trigger = float(genome.get_endogenous_params()["sleep_pressure_trigger"])
    act = _activity(genome)

    assert act.full_sleep_due(trigger - 1e-9) is False
    assert act.full_sleep_due(trigger) is True
    assert act.full_sleep_due(trigger + 0.1) is True


def test_micro_sleep_due_by_pressure_trigger(genome):
    """Форс-порог micro_sleep_pressure_trigger срабатывает даже до интервала."""
    params = genome.get_endogenous_params()
    trigger = float(params["micro_sleep_pressure_trigger"])
    act = _activity(genome)

    # Давление выше форс-порога: сон нужен, хотя интервал ещё не прошёл.
    assert act.micro_sleep_due(trigger, ticks_since_last=0, sp_delta_since_last=0.0) is True
    # Ниже порога, интервала нет и дельты нет — сон не нужен.
    assert (
        act.micro_sleep_due(trigger - 1e-9, ticks_since_last=0, sp_delta_since_last=1.0)
        is False
    )


def test_micro_sleep_due_by_interval_and_delta(genome):
    """Плановый micro-sleep: интервал 500 тиков И накопление ≥ 0.10."""
    params = genome.get_endogenous_params()
    trigger = float(params["micro_sleep_pressure_trigger"])
    interval = int(params["micro_sleep_interval_ticks"])
    delta = float(params["micro_sleep_force_delta"])
    act = _activity(genome)

    below = trigger - 0.01  # ниже форс-порога: решают интервал и дельта
    assert act.micro_sleep_due(below, interval, delta) is True
    # Интервал ещё не прошёл — плановый сон не нужен.
    assert act.micro_sleep_due(below, interval - 1, delta) is False
    # Накопление за интервал меньше force_delta — спать впустую не нужно.
    assert act.micro_sleep_due(below, interval, delta - 1e-9) is False


def test_replay_priority_ordering(genome):
    """Replay берёт топ-20 по |v|·0.5^(age/1000), а не первые 20 из истории."""
    # tick 1..100, history-порядок: новые сверху (tick 100 → 1).
    # tick > 80 → v=0 (первые 20 в истории имеют нулевую валентность, приоритет 0);
    # tick 1..80 → v=±1 (ненулевой приоритет).
    records = []
    for tick in range(100, 0, -1):
        scalar = 0.0 if tick > 80 else (1.0 if tick % 2 == 0 else -1.0)
        records.append(_MockRecord(tick=tick, scalar=scalar))

    act = _activity(genome, records)
    selected = act._replay(20)

    assert len(selected) == 20
    # Выбраны только события с ненулевой валентностью…
    assert all(abs(record.valence.scalar) > 0 for record in selected)
    # …а «первые 20» из истории — все с нулевой (значит, это не они).
    assert all(abs(record.valence.scalar) == 0 for record in records[:20])

    # Порядок строго по убыванию приоритета §5.
    priorities = [
        abs(record.valence.scalar) * 0.5 ** ((100 - record.tick) / 1000.0)
        for record in selected
    ]
    assert priorities == sorted(priorities, reverse=True)


def test_prune_preserves_structure(genome):
    """_prune() — заглушка 0 и не трогает историю (append-only)."""
    records = _make_records(50)
    store = _MockStore(records)
    act = EndogenousActivity(genome, cast("StateStore", store))

    before = [record.tick for record in store.history(limit=1000)]
    pruned = act._prune()
    after = [record.tick for record in store.history(limit=1000)]

    assert pruned == 0
    assert after == before


def test_sleep_report_complete(genome):
    """SleepReport заполнен числами в обоих режимах, и mode не перепутан."""
    act = _activity(genome, _make_records(100))
    full = act.sleep_cycle(Mode.STABILITY)
    micro = act.sleep_cycle(Mode.PROTECTION)

    # Оба режима: _full_sleep → STABILITY, _micro_sleep → PROTECTION.
    assert full.mode == Mode.STABILITY
    assert micro.mode == Mode.PROTECTION

    numeric_fields = (
        "replayed", "twitches", "pruned", "consolidated",
        "predictor_error_before", "predictor_error_after",
        "self_error_before", "self_error_after",
        "calibration_error", "sleep_pressure_before", "sleep_pressure_after",
    )
    for report in (full, micro):
        for name in numeric_fields:
            value = getattr(report, name)
            assert isinstance(value, (int, float)) and not isinstance(value, bool)

    # replayed — именно int (len списка), а не сам список.
    assert isinstance(full.replayed, int)
    assert isinstance(micro.replayed, int)
