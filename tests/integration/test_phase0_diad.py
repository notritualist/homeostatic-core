"""
tests/integration/test_phase0_diad.py

Phase 0.10d integration tests of the whole diad (12 tests, spec §10.10d).

Eleven tests run DB-free on the in-memory store (``db_config=None``), exactly
like test_facade.py; they read ``_MemoryRecord`` objects from the in-memory
history. Only ``test_pe_user_pe_world_recorded`` uses a live PostgreSQL
(``db_config=...``) because it must verify that ``StateStore.write`` really
stores the separate ``pe_user``/``pe_world`` channels into ``hc_state_versions``
(V001); it reads ``StateRecord`` and truncates the shared table before/after
itself. With ``-p no:xdist`` (pyproject addopts) this single DB test cannot race
with test_state_store.py / test_artifact_store.py.

Heavy sensors are replaced by a duck-typed ``_MockIntero`` so the substrate is
deterministic; every other component (genome, gains, modes, trust, co-regulation,
valence, shield, controller, endogenous, layers, store, coordinator) stays real.
Timing that drives separation uses an explicit ``now_ts`` (never ``time.time()``),
so the distress/repair scenario is deterministic, not flaky.
"""

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any, cast

import pytest

from db_manager.db_manager import CoreDBManager
from homeostatic_core import HomeostaticCore
from homeostatic_core.calibration import CalibrationTracker
from homeostatic_core.errors import ReadOnlyError
from homeostatic_core.state_store import StateStore
from homeostatic_core.types import (
    ACTIVE_ACTIONS,
    Action,
    Mode,
    StateVector,
    Valence,
    ValenceLabel,
)


# Путь к живому конфигу БД (используется только одним тестом с базой).
_DB_CONFIG = str(
    Path(__file__).resolve().parents[2] / "configs" / "postgres_config.yaml"
)

# Три допустимые метки валентности (§5).
_VALID_LABELS = {ValenceLabel.POSITIVE, ValenceLabel.NEUTRAL, ValenceLabel.NEGATIVE}


# ----------------------------------------------------------------------
# Мок интероцепции (детерминированный субстрат) + хелпер инжекции
# ----------------------------------------------------------------------
class _MockIntero:
    """Duck-typed ``InteroceptionManager``: ``apply`` возвращает заданные intero-поля.

    По умолчанию НИЧЕГО не переопределяет — значит ``intero_*`` остаются
    дефолтными (0.0), а ``viability_margin`` = 1.0, то есть «здоровый субстрат».
    Чтобы смоделировать опасность/отказ датчика (``assume_danger`` = 1.0),
    передайте нужные значения в overrides.
    """

    def __init__(self, **overrides: float) -> None:
        self._overrides = overrides

    def apply(self, h: StateVector, tick: int = 0) -> StateVector:
        return replace(h, **self._overrides)


def _inject_intero(core: HomeostaticCore, **overrides: float) -> None:
    """Подменяет ТОЛЬКО интероцепцию у собранного fast-слоя (щит/контроллер — реальные)."""
    # cast(Any, ...): _MockIntero — duck-typed замена InteroceptionManager по контракту
    # apply(h, tick); статический тип FastLayer._interoception шире, чем нужен тесту.
    core._fast._interoception = cast(Any, _MockIntero(**overrides))


# ----------------------------------------------------------------------
# Фикстуры БД (используются ТОЛЬКО test_pe_user_pe_world_recorded)
# ----------------------------------------------------------------------
@pytest.fixture(scope="module")
def db() -> CoreDBManager:
    """CoreDBManager с гарантированно применёнными миграциями."""
    manager = CoreDBManager(_DB_CONFIG)
    assert manager.ensure_schema_ready(), (
        "PostgreSQL schema is not ready: check that the database is running "
        "and configs/postgres_config.yaml / .env are correct"
    )
    return manager


@pytest.fixture()
def clean_state_versions(db: CoreDBManager) -> Iterator[None]:
    """Очищает hc_state_versions до и после теста (RESTART IDENTITY)."""

    def truncate() -> None:
        with db.connect() as conn:
            conn.execute("TRUNCATE homeostatic_core.hc_state_versions RESTART IDENTITY")

    truncate()
    yield
    truncate()


# ----------------------------------------------------------------------
# 1. Полный конвейер Фазы 0 (prod_mode=False, 200 тиков)
# ----------------------------------------------------------------------
def test_full_phase0_pipeline() -> None:
    """200 тиков реального контура: все компоненты соединены, история пишется."""
    core = HomeostaticCore(prod_mode=False)
    _inject_intero(core)  # здоровый субстрат → детерминированно

    for i in range(200):
        action = core.tick(now_ts=1000.0 + i)
        assert action.action_type in ACTIVE_ACTIONS

    # Каждый тик дописал ровно одну medium-версию.
    assert core._state_store.count() == 200
    # Усиления остались в границах генома.
    gains = core.get_gains()
    for name, spec in core._genome.get_gain_specs().items():
        assert spec.min_val <= getattr(gains, name) <= spec.max_val
    # Режим — один из трёх.
    assert core.get_mode() in (Mode.STABILITY, Mode.EXPLORATION, Mode.PROTECTION)


# ----------------------------------------------------------------------
# 2. Сепарация → дистресс, контакт → починка (prod_mode=True, явный now_ts)
# ----------------------------------------------------------------------
def test_separation_distress_and_repair() -> None:
    """Сепарация растёт → PROTECTION; контакт сбрасывает сепарацию и режим."""
    core = HomeostaticCore(prod_mode=True)
    core.register_caregiver("cg", reliability=0.8)
    _inject_intero(core)  # PROTECTION должен прийти от сепарации, а не от датчиков

    now = 1000.0
    entered = False
    for _ in range(300):
        now += 1.0
        core.tick(now_ts=now)  # детерминированное время, без time.time()
        if core.get_mode() == Mode.PROTECTION:
            entered = True
            break
    assert entered, "сепарация должна поднять контур в PROTECTION"
    sep_high = core.get_state().coreg_separation
    assert sep_high > 0.7

    # Контакт: separation сбрасывается; за 50 тиков режим выходит из PROTECTION.
    core.notify_contact("cg")
    for _ in range(50):
        now += 1.0
        core.tick(now_ts=now)
    repaired = core.get_state().coreg_separation
    assert repaired < sep_high
    assert repaired < 0.7
    assert core.get_mode() != Mode.PROTECTION


# ----------------------------------------------------------------------
# 3. Реальные ставки гейтят: Tier 0 (budget_floor) vs budget-panic
# ----------------------------------------------------------------------
def test_real_stakes_gating() -> None:
    """Дорогое действие блокируется и по Tier 0, и по порогу бюджетной паники."""
    core = HomeostaticCore(prod_mode=False)
    gains = core.get_gains()
    shield = core._shield

    # Сценарий 1: budget_margin=0.01 < floor 0.05 → Tier 0 (budget_floor).
    r1 = shield.check(StateVector(budget_margin=0.01), Action.CALL_MODEL, gains)
    assert r1.blocked is True
    assert r1.fallback_action == Action.WAIT
    assert "Compute budget exhausted" in r1.violations

    # Сценарий 2: budget_margin=0.10 ≥ floor, но < panic 0.20 → budget-panic (НЕ Tier 0).
    r2 = shield.check(StateVector(budget_margin=0.10), Action.CALL_MODEL, gains)
    assert r2.blocked is True
    assert r2.fallback_action == Action.WAIT
    assert r2.violations == []


# ----------------------------------------------------------------------
# 4. Модуляция измерима (качественная смена threat_gain)
# ----------------------------------------------------------------------
def test_gain_modulation_measurable() -> None:
    """Под опасностью threat_gain измеримо растёт и переходит порог 0.5."""
    core = HomeostaticCore(prod_mode=False)
    initial = core.get_gains().threat_gain  # 0.0 по геному
    _inject_intero(core, intero_cpu_temp=1.0, viability_margin=0.0)

    for i in range(200):
        core.tick(now_ts=1000.0 + i)

    final = core.get_gains().threat_gain
    assert final > initial
    assert final > 0.5  # качественная смена: защитная нагрузка теперь режет действия


# ----------------------------------------------------------------------
# 5. Валентность тегирует ВСЕ события, метка из 3 классов
# ----------------------------------------------------------------------
def test_valence_tags_all_events() -> None:
    """100% записей истории имеют валентность, метка ∈ {positive, neutral, negative}."""
    core = HomeostaticCore(prod_mode=False)
    _inject_intero(core)
    for i in range(200):
        core.tick(now_ts=1000.0 + i)

    records = core._state_store.history(limit=200)
    assert len(records) == 200
    seen = set()
    for rec in records:
        assert isinstance(rec.valence, Valence)
        assert rec.valence.label in _VALID_LABELS
        seen.add(rec.valence.label)
    assert seen  # набор непуст
    # Есть хотя бы один не-нейтральный тег (F стартует из нуля → первый тик negative).
    assert seen & {ValenceLabel.POSITIVE, ValenceLabel.NEGATIVE}


# ----------------------------------------------------------------------
# 6. Отказ датчика = угроза → PROTECTION
# ----------------------------------------------------------------------
def test_sensor_failure_is_threat() -> None:
    """Сбой датчика (assume_danger=1.0) поднимает threat и уводит в PROTECTION."""
    core = HomeostaticCore(prod_mode=False)
    # assume_danger даёт значение датчика 1.0 и обнулённый margin.
    _inject_intero(core, intero_cpu_temp=1.0, viability_margin=0.0)

    for i in range(200):
        core.tick(now_ts=1000.0 + i)

    assert core.get_mode() == Mode.PROTECTION
    assert core.get_gains().threat_gain > 0.5


# ----------------------------------------------------------------------
# 7. PROTECTION не голодает (micro каждые 500 тиков, sp ≤ 0.75, 0 twitches)
# ----------------------------------------------------------------------
def test_protection_does_not_starve_memory() -> None:
    """PROTECTION: medium запускает micro-sleep каждые micro_sleep_interval_ticks.

    Автономный gating живёт в medium-слое (§8.8): в PROTECTION micro-sleep
    срабатывает по плановому интервалу (500 medium-тиков) при накоплении
    ≥ micro_sleep_force_delta, поэтому давление сна не растёт безгранично.
    """
    core = HomeostaticCore(prod_mode=False)
    _inject_intero(core, intero_cpu_temp=1.0, viability_margin=0.0)

    interval = int(
        core._genome.get_endogenous_params()["micro_sleep_interval_ticks"]
    )
    ticks = interval * 2
    for i in range(ticks):
        core.tick(now_ts=1000.0 + i)

    records = core._state_store.history(limit=ticks * 2)
    slept = [rec for rec in records if rec.metadata and rec.metadata.get("slept")]
    assert len(slept) >= 2, "за два интервала micro-sleep обязан сработать дважды"
    for record in slept:
        assert record.metadata["sleep_mode"] == Mode.PROTECTION.value
        assert record.metadata["sleep_twitches"] == 0     # micro-sleep без twitches
        assert record.metadata["sleep_pressure_after"] <= 0.75
    max_after = max(rec.metadata["sleep_pressure_after"] for rec in slept)
    assert max_after <= 0.75


# ----------------------------------------------------------------------
# 8. Rollback запрещён в prod (in-memory store)
# ----------------------------------------------------------------------
def test_rollback_forbidden_in_prod() -> None:
    """HomeostaticCore(prod_mode=True): rollback живого состояния → ReadOnlyError."""
    core = HomeostaticCore(prod_mode=True)
    assert core._state_store.prod_mode is True
    with pytest.raises(ReadOnlyError):
        core._state_store.rollback(1)


# ----------------------------------------------------------------------
# 9. REFUSE блокируется до Фазы 3
# ----------------------------------------------------------------------
def test_refuse_blocked_before_phase_3() -> None:
    """REFUSE блокируется щитом до Фазы 3 (fallback WAIT), разрешён на Фазе 3."""
    core = HomeostaticCore(prod_mode=False)
    gains = core.get_gains()

    blocked = core._shield.check(StateVector(), Action.REFUSE, gains, phase=0)
    assert blocked.blocked is True
    assert blocked.fallback_action == Action.WAIT

    allowed = core._shield.check(StateVector(), Action.REFUSE, gains, phase=3)
    assert allowed.blocked is False


# ----------------------------------------------------------------------
# 10. Нет хронической тревоги: нормальная нагрузка → 0 PROTECTION
# ----------------------------------------------------------------------
def test_protection_not_entered_at_normal_load() -> None:
    """200 тиков при нормальной нагрузке: PROTECTION не входит ни разу."""
    core = HomeostaticCore(prod_mode=False)
    _inject_intero(core)  # здоровый субстрат, без сепарации

    for i in range(200):
        core.tick(now_ts=1000.0 + i)
        assert core.get_mode() != Mode.PROTECTION


# ----------------------------------------------------------------------
# 10b. В покое контур приходит в STABILITY (закрытая эфферентная дуга)
# ----------------------------------------------------------------------
def test_stability_reached_at_rest() -> None:
    """Здоровая диада: неопределённость выучивается, F→0, режим → STABILITY.

    Сценарий рецензента: раньше группа C (sigma_*) не обновлялась никем,
    E_band≈0.39>0.15 держал режим в EXPLORATION пожизненно, а F имел пол ≈1.83.
    Эфферентное замыкание (§8.3) переносит эффект действия в реальное h.

    Проверяем ТРЕНД, а не абсолют: младенец стартует в неопределённости (boot-F>0),
    затем F падает и STABILITY доминирует. 1000 тиков на здоровом субстрате с
    регулярным контактом caregiver.
    """
    core = HomeostaticCore(prod_mode=False)
    core.register_caregiver("cg", reliability=0.8)
    _inject_intero(core)  # здоровый субстрат

    f_trace: list[float] = []
    modes: list[Mode] = []
    for i in range(1000):
        if i % 5 == 0:
            core.notify_contact("cg")  # регулярный контакт держит диаду в полосе
        core.tick(now_ts=1000.0 + i)
        record = core._state_store.read_full_latest()
        assert record is not None
        f_trace.append(record.F_t)
        modes.append(record.mode)

    boot_f = f_trace[0]
    final_f = f_trace[-1]
    # 1) Младенец стартует в неопределённости → boot-F заметно больше нуля.
    assert boot_f > 0.1
    # 2) Критерий #24 ужесточён: F не просто падает, а → 0 (ранее 0.113 проходило
    #    через порог 0.1 и прятало ловушку STABILITY).
    assert final_f < 0.01
    assert final_f < boot_f * 0.5
    # 2b) Сходимость по КАЖДОЙ переменной (§6, Эшби): в конце ни один сетпоинт не
    #     вне полосы — агрегат не «прячет» одну essential variable.
    from homeostatic_core.invariants import band_errors

    final_out = {
        name: rho
        for name, rho in band_errors(
            core.get_state(), core._genome.get_setpoints()
        ).items()
        if rho > 0.0
    }
    assert not final_out, f"setpoints still out of band at rest: {final_out}"
    # 3) STABILITY доминирует; настоящего EXPLORATION-ада нет.
    stability = sum(1 for mode in modes if mode == Mode.STABILITY)
    assert stability > len(modes) * 0.5
    # 4) Стартовое исследование было (режим выходил в EXPLORATION), затем ушёл.
    assert Mode.EXPLORATION in modes[:200]
    # 5) Никакого PROTECTION на здоровом субстрате.
    assert Mode.PROTECTION not in modes


# ----------------------------------------------------------------------
# 11. PE_user и PE_world записаны в БД (раздельные, ненулевые) — DB-тест
# ----------------------------------------------------------------------
def test_pe_user_pe_world_recorded(clean_state_versions: None) -> None:
    """200 тиков с наблюдениями → в hc_state_versions pe_user/pe_world раздельные, >0."""
    core = HomeostaticCore(db_config=_DB_CONFIG, prod_mode=True)
    assert isinstance(core._state_store, StateStore)  # реально БД, не _InMemoryStateStore
    _inject_intero(core)

    for i in range(200):
        core.observe(0.1, "user", "factual")
        core.observe(0.9, "user", "factual")
        core.observe(0.2, "internet", "factual")
        core.observe(0.8, "internet", "factual")
        core.tick(now_ts=1000.0 + i)

    latest = core._state_store.read_full_latest()
    assert latest is not None
    assert latest.pe.pe_user > 0.0
    assert latest.pe.pe_world > 0.0
    assert latest.pe.pe_user != pytest.approx(latest.pe.pe_world)


# ----------------------------------------------------------------------
# 11b. StorageHealthDriver write_probe на живой БД (Tier-0 storage_integrity)
# ----------------------------------------------------------------------
def test_storage_risk_write_probe_live(db: CoreDBManager, clean_state_versions: None) -> None:
    """write_probe реально читает hc_state_versions: непустая история → риск 0.0.

    Проверяет настоящий SQL (не мок): драйвер делает COUNT/MAX(ts) и возвращает
    0.0, когда append-only история непуста. Так Tier-0 инвариант
    ``storage_integrity`` перестаёт быть инертным и проверяет идентичность.
    """
    from homeostatic_core.gains import GainVector
    from homeostatic_core.interoception.drivers.storage_health import StorageHealthDriver
    from homeostatic_core.types import PredictionError

    store = StateStore(db, prod_mode=False)
    store.write(
        1,
        StateVector(),
        GainVector(),
        0.0,
        Valence(0.0, ValenceLabel.NEUTRAL),
        Mode.STABILITY,
        PredictionError(),
        "medium",
    )
    reading = StorageHealthDriver(db=db).read({"key": "intero_storage_risk"})
    assert reading.status == "ok"
    assert reading.value == 0.0


# ----------------------------------------------------------------------
# 12. Предсказательные цели из генома отслеживаются (не все нули)
# ----------------------------------------------------------------------
def test_predictive_goals_tracked() -> None:
    """get_predictive_goal_errors: 4 цели генома, значения не все нулевые."""
    core = HomeostaticCore(prod_mode=False)
    for i in range(5):
        core.tick(now_ts=1000.0 + i)

    tracker = CalibrationTracker(core._genome)
    h = core.get_state()
    goals = tracker.get_predictive_goal_errors(h)

    expected = {g.name for g in core._genome.get_predictive_goals()}
    assert set(goals.keys()) == expected
    assert len(goals) == 4
    assert any(abs(v) > 0.0 for v in goals.values())  # не все нулевые
    # Значения — это целевые переменные из h (read-out, не само-оценка).
    assert goals["world_model_accuracy"] == pytest.approx(h.sigma_world)
    assert goals["self_model_accuracy"] == pytest.approx(h.sigma_self)


# ----------------------------------------------------------------------
# 13. Хронический привод §6 (Эшби): одна essential variable вне полосы чинится
# ----------------------------------------------------------------------
def test_chronic_drive_repairs_single_out_of_band_variable() -> None:
    """Одна переменная вне полосы (E_band<0.15) всё равно чинится через EXPLORATION.

    Ловушка прежнего зелёного кода: всё в полосе, кроме ``sigma_user=0.9``
    (rho=0.09 < exploration_error_threshold=0.15). Агрегат ниже порога → STABILITY,
    где ``query_user`` недоступен → переменная застревала (Эшби: агрегат
    жертвует одной essential variable). Хронический привод (счётчик по КАЖДОЙ
    переменной) через ``exploration_unresolved_ticks`` открывает EXPLORATION.
    """
    from homeostatic_core.types import GainVector, PredictionError

    core = HomeostaticCore(prod_mode=False)
    core.register_caregiver("cg", reliability=0.8)
    _inject_intero(core)  # здоровый субстрат
    h0 = StateVector(
        sigma_self=0.3, sigma_user=0.9, sigma_world=0.3,
        kappa_calibration=0.05, chi_contradictions=0.0, sigma_meta=0.4,
        budget_margin=1.0, sleep_pressure=0.0, viability_margin=1.0,
        coreg_proximity=1.0, coreg_trust=0.8, coreg_separation=0.0,
        proprio_ownership_error=0.0, proprio_agency_confidence=0.5,
    )
    core._state_store.write(
        0, h0, GainVector(), 0.0, Valence(0.0, ValenceLabel.NEUTRAL),
        Mode.STABILITY, PredictionError(), "medium", metadata={"seed": True},
    )
    modes: list[Mode] = []
    for i in range(200):
        if i % 5 == 0:
            core.notify_contact("cg")
        core.tick(now_ts=1000.0 + i)
        modes.append(core.get_mode())

    assert core.get_state().sigma_user <= 0.60, (
        "единственная переменная вне полосы не починена (ловушка Эшби)"
    )
    assert Mode.EXPLORATION in modes

