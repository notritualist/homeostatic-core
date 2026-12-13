"""
tests/unit/test_fallback.py

Unit tests for the Phase 0.9a predictor-free FallbackPolicy, DB-free.

Confirms the safe action choice (WAIT by default, QUERY_USER when separation is
high), that the allowed actions AND the separation threshold both come from
tier_1.fallback of the genome (not module constants), and that the fallback
never returns REFUSE.
"""

import pytest
import yaml

from homeostatic_core.fallback_policy import FallbackPolicy
from homeostatic_core.genome_registry import GenomeRegistry
from homeostatic_core.types import Action, StateVector


@pytest.fixture(scope="module")
def genome():
    registry = GenomeRegistry()
    registry.load_yaml()
    return registry


def _policy_from_fallback(tmp_path, fallback: dict) -> FallbackPolicy:
    """Собирает FallbackPolicy из минимального временного генома (только fallback)."""
    path = tmp_path / "genome.yaml"
    path.write_text(
        yaml.safe_dump(
            {"version": 1, "generation": 1, "tier_1": {"fallback": fallback}}
        ),
        encoding="utf-8",
    )
    registry = GenomeRegistry()
    registry.load_yaml(path)
    return FallbackPolicy(registry)


def test_choose_wait_when_low_separation(genome):
    """Низкая сепарация → WAIT."""
    policy = FallbackPolicy(genome)
    assert policy.choose(StateVector(coreg_separation=0.1)) == Action.WAIT


def test_choose_query_user_when_high_separation(genome):
    """Высокая сепарация (выше порога 0.50) → QUERY_USER."""
    policy = FallbackPolicy(genome)
    assert policy.choose(StateVector(coreg_separation=0.8)) == Action.QUERY_USER


def test_fallback_respects_genome_threshold(tmp_path):
    """Порог читается из генома: свой геном с порогом 0.90 сдвигает переключение."""
    policy = _policy_from_fallback(
        tmp_path,
        {"safe_actions": ["wait", "query_user"], "separation_repair_threshold": 0.90},
    )
    # 0.70 выше дефолтных 0.50, но ниже нового порога 0.90 → всё ещё WAIT.
    assert policy.choose(StateVector(coreg_separation=0.70)) == Action.WAIT
    assert policy.choose(StateVector(coreg_separation=0.95)) == Action.QUERY_USER


def test_fallback_respects_safe_actions(tmp_path):
    """Если QUERY_USER не в safe_actions — при высокой сепарации остаётся WAIT."""
    policy = _policy_from_fallback(
        tmp_path,
        {"safe_actions": ["wait"], "separation_repair_threshold": 0.50},
    )
    assert policy.choose(StateVector(coreg_separation=0.9)) == Action.WAIT


def test_fallback_never_refuses(genome):
    """Fallback всегда возвращает активное действие, никогда REFUSE."""
    policy = FallbackPolicy(genome)
    for sep in (0.0, 0.3, 0.6, 0.9):
        result = policy.choose(StateVector(coreg_separation=sep))
        assert result != Action.REFUSE
        assert result in (Action.WAIT, Action.QUERY_USER)
