"""
tests/unit/test_genome_registry.py

Unit tests for the Phase 0.5 read-only genome registry.

The file covers 30 tests: loading and typed getters, Tier 0 invariants,
Tier 2 slots, predictive goals, separate PE parameters, explicit validation,
one-shot loading, eval-free modules and the PostgreSQL roundtrip.

The PostgreSQL tests use a live database through CoreDBManager and fail
(do not skip) when it is unavailable. The clean_genome_registry fixture is
autouse and truncates homeostatic_core.hc_genome_registry before and after
every test, so the roundtrip test always starts from an empty table.
Do not run this file concurrently with another pytest process against the
same database.
"""

import ast
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml

import homeostatic_core.genome_registry as genome_registry_module
import homeostatic_core.invariants as invariants_module
from db_manager.db_manager import CoreDBManager
from homeostatic_core.errors import ConfigError, NotLoadedError, ReadOnlyError
from homeostatic_core.genome_registry import (
    DEFAULT_GENOME_PATH,
    GainSpec,
    GenomeRegistry,
    InvariantSpec,
    PlasticityWindow,
    PredictiveGoal,
    SetpointSpec,
)
from homeostatic_core.types import GainVector, StateVector


@pytest.fixture(scope="module")
def genome_path() -> Path:
    """Путь к геному ядра внутри пакета (src/homeostatic_core/configs)."""
    return DEFAULT_GENOME_PATH


@pytest.fixture(scope="module")
def db() -> CoreDBManager:
    """Создаёт CoreDBManager и гарантирует, что миграции применены."""
    manager = CoreDBManager()
    assert manager.ensure_schema_ready(), (
        "PostgreSQL schema is not ready: check that the database is running "
        "and configs/postgres_config.yaml / .env are correct"
    )
    return manager


@pytest.fixture(autouse=True)
def clean_genome_registry(db: CoreDBManager) -> Iterator[None]:
    """Очищает hc_genome_registry до и после каждого теста.

    На таблице нет внешних FK, поэтому TRUNCATE без CASCADE разрешён.
    RESTART IDENTITY безопасен, хотя в V002 нет serial-колонки.
    """
    def truncate() -> None:
        with db.connect() as conn:
            conn.execute(
                "TRUNCATE homeostatic_core.hc_genome_registry RESTART IDENTITY"
            )

    truncate()
    yield
    truncate()


@pytest.fixture(scope="module")
def registry(genome_path: Path) -> GenomeRegistry:
    """Свежий реестр, загруженный один раз на весь модуль."""
    instance = GenomeRegistry()
    instance.load_yaml(genome_path)
    return instance


def _tier2_by_path(registry: GenomeRegistry) -> dict[str, dict[str, Any]]:
    """Возвращает слоты Tier 2, разложенные по их path."""
    return {item["path"]: item for item in registry.get_tier2_items()}


def _load_modified(
    genome_path: Path,
    tmp_path: Path,
    mutate: Callable[[dict[str, Any]], None],
) -> GenomeRegistry:
    """Загружает копию генома, предварительно испорченную через mutate.

    Используется вместо мутации ``_data`` руками: временный YAML проходит
    обычный путь load_yaml, поэтому тест проверяет реальное поведение.
    """
    data = yaml.safe_load(genome_path.read_text(encoding="utf-8"))
    mutate(data)
    target = tmp_path / "bad_genome.yaml"
    target.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    instance = GenomeRegistry()
    instance.load_yaml(target)
    return instance


def test_load_valid(registry: GenomeRegistry) -> None:
    """Валидный genome.yaml загружается и проходит структурную проверку."""
    assert registry.is_loaded is True
    assert registry.is_frozen is False
    assert registry.validate() == []


def test_get_setpoint(registry: GenomeRegistry) -> None:
    """Сетпоинт sigma_self читается как SetpointSpec с полосой 0.2..0.5."""
    spec = registry.get_setpoint("sigma_self")
    assert isinstance(spec, SetpointSpec)
    assert spec.name == "sigma_self"
    assert spec.min_val == pytest.approx(0.20)
    assert spec.max_val == pytest.approx(0.50)


def test_gain_bounds_exactly_seven(registry: GenomeRegistry) -> None:
    """В gain_bounds ровно семь gain'ов, совпадающих с GainVector."""
    specs = registry.get_gain_specs()
    assert set(specs) == set(GainVector.field_names())
    assert len(specs) == 7
    assert isinstance(specs["threat_gain"], GainSpec)


def test_threat_knee_present_and_in_range(registry: GenomeRegistry) -> None:
    """threat_knee присутствует и строго лежит внутри (0, 1)."""
    coefficients = registry.get_gain_coefficients("threat_gain")
    assert "threat_knee" in coefficients
    knee = coefficients["threat_knee"]
    assert 0.0 < knee < 1.0
    assert knee == pytest.approx(0.80)


def test_viability_knee_matches_threat_knee(registry: GenomeRegistry) -> None:
    """Колено viability совпадает с коленом threat_gain."""
    viability_knee = registry.get_viability_params()["knee"]
    threat_knee = registry.get_gain_coefficients("threat_gain")["threat_knee"]
    assert viability_knee == pytest.approx(threat_knee)


def test_micro_sleep_params_present(registry: GenomeRegistry) -> None:
    """Четыре параметра micro_sleep присутствуют со значениями из §8.8."""
    endogenous = registry.get_endogenous_params()
    assert endogenous["micro_sleep_interval_ticks"] == 500
    assert endogenous["micro_sleep_batch"] == 20
    assert endogenous["micro_sleep_pressure_trigger"] == pytest.approx(0.65)
    assert endogenous["micro_sleep_force_delta"] == pytest.approx(0.10)


def test_f_saturation_present_and_positive(registry: GenomeRegistry) -> None:
    """f_saturation присутствует и положителен."""
    saturation = registry.get_endogenous_params()["f_saturation"]
    assert saturation > 0
    assert saturation == pytest.approx(2.5)


def test_yoked_params_present(registry: GenomeRegistry) -> None:
    """Yoked-параметры: непустой seeds и ratio_target внутри (0, 1)."""
    yoked = registry.get_yoked_params()
    assert isinstance(yoked["seeds"], list)
    assert len(yoked["seeds"]) == 5
    assert 0.0 < yoked["ratio_target"] < 1.0


def test_tier2_refuse_slot_disabled(registry: GenomeRegistry) -> None:
    """Слот autonomy.refuse_enabled выключен и доступен с Фазы 3."""
    slot = _tier2_by_path(registry)["tier_2.autonomy.refuse_enabled"]
    assert slot["value"] is False
    assert slot["available_from_phase"] == 3


def test_tier2_reproduction_intent_slot(registry: GenomeRegistry) -> None:
    """Слот reproduction.intent присутствует с дефолтом 0.0."""
    slot = _tier2_by_path(registry)["tier_2.reproduction.intent"]
    assert slot["value"] == 0.0
    assert slot["available_from_phase"] == 3


def test_tier2_reproduction_participants_slot(registry: GenomeRegistry) -> None:
    """Слот reproduction.participants присутствует с пустым списком."""
    slot = _tier2_by_path(registry)["tier_2.reproduction.participants"]
    assert slot["value"] == []
    assert slot["available_from_phase"] == 3


def test_tier2_reproduction_commitment_slot(registry: GenomeRegistry) -> None:
    """Слот reproduction.commitment присутствует с дефолтом 0.0."""
    slot = _tier2_by_path(registry)["tier_2.reproduction.commitment"]
    assert slot["value"] == 0.0
    assert slot["available_from_phase"] == 3


def test_tier2_reproduction_abandonment_threshold_slot(
    registry: GenomeRegistry,
) -> None:
    """Слот abandonment_threshold присутствует с дефолтом 0.2."""
    slot = _tier2_by_path(registry)[
        "tier_2.reproduction.abandonment_threshold"
    ]
    assert slot["value"] == pytest.approx(0.2)
    assert slot["available_from_phase"] == 3


def test_predictive_goals_present(registry: GenomeRegistry) -> None:
    """В геноме ровно четыре predictive goal с ожидаемыми именами."""
    goals = registry.get_predictive_goals()
    assert len(goals) == 4
    assert {goal.name for goal in goals} == {
        "world_model_accuracy",
        "self_model_accuracy",
        "belief_coherence",
        "calibration_accuracy",
    }
    assert all(isinstance(goal, PredictiveGoal) for goal in goals)


def test_predictive_goals_have_referents(registry: GenomeRegistry) -> None:
    """У каждой цели непустой внешний референт из допустимого набора."""
    allowed = {
        "task_outcome",
        "own_trajectory",
        "cross_validation",
        "external_outcome",
    }
    for goal in registry.get_predictive_goals():
        assert isinstance(goal.referent, str)
        assert goal.referent.strip()
        assert goal.referent in allowed


def test_pe_params_present(registry: GenomeRegistry) -> None:
    """Все три параметра prediction_error присутствуют и корректны."""
    pe = registry.get_pe_params()
    assert pe["pe_user_smoothing"] == pytest.approx(0.3)
    assert pe["pe_world_smoothing"] == pytest.approx(0.3)
    assert pe["pe_calibration_window"] == 100


def test_check_invariants_pass(registry: GenomeRegistry) -> None:
    """Дефолтный StateVector не нарушает ни одного инварианта."""
    assert registry.check_invariants(StateVector()) == []


def test_check_invariants_gpu_violation(registry: GenomeRegistry) -> None:
    """Перегрев GPU даёт сообщение gpu_temp_ceiling."""
    violations = registry.check_invariants(StateVector(intero_gpu_temp=1.2))
    assert "GPU temperature beyond danger" in violations


def test_check_invariants_budget_violation(registry: GenomeRegistry) -> None:
    """Истощённый бюджет даёт сообщение budget_floor."""
    violations = registry.check_invariants(StateVector(budget_margin=0.01))
    assert "Compute budget exhausted" in violations


def test_load_twice_raises(genome_path: Path) -> None:
    """Второй load_yaml на том же инстансе — ReadOnlyError, даже с тем же путём."""
    instance = GenomeRegistry()
    instance.load_yaml(genome_path)
    with pytest.raises(ReadOnlyError):
        instance.load_yaml(genome_path)


def test_unloaded_access_raises() -> None:
    """Обращение к геттеру без загрузки — NotLoadedError."""
    instance = GenomeRegistry()
    with pytest.raises(NotLoadedError):
        instance.get_setpoint("sigma_self")


def test_missing_tier0_fails(genome_path: Path, tmp_path: Path) -> None:
    """Геном без tier_0 загружается, но validate() возвращает ошибку."""
    def mutate(data: dict[str, Any]) -> None:
        data.pop("tier_0")

    instance = _load_modified(genome_path, tmp_path, mutate)
    assert instance.validate() != []


def test_min_greater_max_fails(genome_path: Path, tmp_path: Path) -> None:
    """Сетпоинт с min > max ловится validate(), а не падением загрузки."""
    def mutate(data: dict[str, Any]) -> None:
        data["tier_1"]["setpoints"]["sigma_self"] = {"min": 0.9, "max": 0.1}

    instance = _load_modified(genome_path, tmp_path, mutate)
    errors = instance.validate()
    assert errors != []
    assert any("min > max" in error for error in errors)


def test_unknown_operator_raises() -> None:
    """Неизвестный оператор в InvariantSpec.check — ConfigError."""
    spec = InvariantSpec(
        name="bad_operator",
        param="intero_gpu_temp",
        operator="~=",
        threshold=1.0,
        message="bad operator",
    )
    with pytest.raises(ConfigError):
        spec.check(StateVector())


def test_unknown_param_raises() -> None:
    """Неизвестное поле StateVector в InvariantSpec.check — ConfigError."""
    spec = InvariantSpec(
        name="bad_param",
        param="nonexistent_field",
        operator="<",
        threshold=1.0,
        message="bad param",
    )
    with pytest.raises(ConfigError):
        spec.check(StateVector())


def test_no_eval_in_module() -> None:
    """В genome_registry.py и invariants.py нет eval/exec/compile/__import__."""
    forbidden = {"eval", "exec", "compile", "__import__"}
    for module in (genome_registry_module, invariants_module):
        assert module.__file__ is not None
        source = Path(module.__file__).read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(module.__file__))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id in forbidden
            ):
                pytest.fail(
                    f"{module.__name__} uses forbidden call "
                    f"{node.func.id!r} at line {node.lineno}"
                )


def test_plasticity_windows_parsed(registry: GenomeRegistry) -> None:
    """Окна пластичности парсятся, close: null превращается в None."""
    predictor = registry.get_plasticity_window("predictor")
    assert isinstance(predictor, PlasticityWindow)
    assert predictor.open_tick == 500
    assert predictor.close_tick is None

    narrative = registry.get_plasticity_window("narrative")
    assert narrative.open_tick == 20000
    assert narrative.close_tick is None

    interoception = registry.get_plasticity_window("interoception")
    assert interoception.open_tick == 0
    assert interoception.close_tick == 10000
    assert interoception.rate_multiplier == pytest.approx(2.0)


def test_llm_gate_parsed(registry: GenomeRegistry) -> None:
    """llm_gate парсится: forbid_first_person_before — именно bool True."""
    gate = registry.get_llm_gate()
    assert gate["narrative_allowed_from_tick"] == 20000
    assert gate["forbid_first_person_before"] is True
    assert gate["self_report_source"] == "state_readout"


def test_save_load_db_roundtrip(
    registry: GenomeRegistry, db: CoreDBManager
) -> None:
    """Сохранение в V002 и обратная загрузка не теряют ключевые поля."""
    registry.save_to_db(db, provenance="initial", generation=1)

    reloaded = GenomeRegistry()
    reloaded.load_from_db(db)
    assert reloaded.is_loaded is True

    # Сравниваем секции через геттеры, а не сырой JSONB.
    assert reloaded.get_invariants() == registry.get_invariants()
    assert reloaded.get_gain_spec("threat_gain") == registry.get_gain_spec(
        "threat_gain"
    )
    assert reloaded.get_gain_coefficients(
        "threat_gain"
    ) == registry.get_gain_coefficients("threat_gain")
    assert reloaded.get_predictive_goals() == registry.get_predictive_goals()
    assert reloaded.get_plasticity_window(
        "predictor"
    ) == registry.get_plasticity_window("predictor")
    assert reloaded.get_pe_params() == registry.get_pe_params()
    assert reloaded.get_tier2_items() == registry.get_tier2_items()

    # Метки V002 (generation/provenance) не восстанавливаются в _data,
    # поэтому проверяем их отдельным SELECT.
    with db.connect() as conn:
        row = conn.execute(
            "SELECT generation, provenance "
            "FROM homeostatic_core.hc_genome_registry "
            "WHERE param_path = 'tier_0'"
        ).fetchone()
        total_row = conn.execute(
            "SELECT count(*) FROM homeostatic_core.hc_genome_registry "
            "WHERE generation = 1 AND provenance = 'initial'"
        ).fetchone()

    assert row is not None
    assert row[0] == 1
    assert row[1] == "initial"
    assert total_row is not None
    assert total_row[0] == 6


def test_priority_weights_present(registry: GenomeRegistry) -> None:
    """Все семь групп приоритетов Tier 0 читаются с ожидаемыми весами."""
    expected = {
        "tier0_intero": 100.0,
        "resource": 100.0,
        "calibration": 10.0,
        "coregulation": 10.0,
        "proprioception": 1.0,
        "epistemic": 1.0,
        "exploration": 0.1,
    }
    for group, value in expected.items():
        assert registry.get_priority_weight(group) == pytest.approx(value)
