"""
scripts/run_ablations.py

Skeptic-facing CLI: runs the Phase-0 ablations and prints PASS/FAIL (§15).

Each ablation disables one mechanism of the loop and checks that the expected
causal effect appears (baseline vs disabled). Seven ablations are feasible on
Phase 0; A2/A3/A3b/A11 need the Phase-1 models (trainable Predictor / SelfModel
/ YokedModel) and A8 (full endogenous off) needs long STABILITY accumulation —
these are reported as deferred.

Exit code: 0 if every feasible ablation passes, 1 otherwise.

Usage:
    python scripts/run_ablations.py
"""

import logging
import sys
from pathlib import Path

# Запуск без установки: добавляем src и корень (для пакета tests) в sys.path.
ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
for _path in (str(SRC), str(ROOT)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from tests.ablations.harness import run_all  # noqa: E402  (после правки sys.path)

__version__ = "1.0.0"
__description__ = "Phase-0 ablation runner CLI (baseline vs disabled mechanism)"

# Логгер для модуля
logger = logging.getLogger(__name__)


def main() -> int:
    """Прогоняет все абляции Фазы 0 и печатает таблицу PASS/FAIL."""
    logging.basicConfig(level=logging.ERROR, format="%(levelname)s %(name)s: %(message)s")

    print("homeostatic-core — Phase 0 ablations (§15.1)")
    print("=" * 90)
    results = run_all()
    for result in results:
        print(result.line())
        if not result.passed:
            print(f"     expected: {result.expected_effect}")
            print(f"     observed: {result.details}")
    passed = sum(1 for result in results if result.passed)
    print("-" * 90)
    print(f"result: {passed}/{len(results)} ablations passed (Phase 0)")
    print("deferred to Phase 1: A2, A3, A3b, A8, A11")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
