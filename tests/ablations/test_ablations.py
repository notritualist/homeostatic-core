"""
tests/ablations/test_ablations.py

Pytest entry points for the Phase-0 ablations (§15.1, §15.3).

Each test runs one ablation (baseline vs disabled mechanism) via the shared
harness and asserts the expected causal effect is present. Seven ablations are
feasible on Phase 0; A2/A3/A3b/A11 need the Phase-1 models (trainable
Predictor / SelfModel / YokedModel) and A8 (full endogenous off) needs long
STABILITY accumulation before the full-sleep trigger fires — both are deferred.
"""

import pytest

from . import harness

# Семь абляций, выполнимых на Фазе 0 (без обучаемых моделей).
_CASES = [
    ("A1", harness.ablation_a1),
    ("A4", harness.ablation_a4),
    ("A5", harness.ablation_a5),
    ("A6", harness.ablation_a6),
    ("A7", harness.ablation_a7),
    ("A9", harness.ablation_a9),
    ("A10", harness.ablation_a10),
]


@pytest.mark.parametrize(
    "ablation_id,runner", _CASES, ids=[case[0] for case in _CASES]
)
def test_ablation_expected_effect(ablation_id: str, runner) -> None:
    """Абляция показывает ожидаемый эффект (механизм причинен)."""
    result = runner()
    assert result.passed, (
        f"{ablation_id} ({result.name}) failed: expected '{result.expected_effect}', "
        f"observed {result.details}"
    )
