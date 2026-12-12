"""
tests/unit/test_smoke.py

Smoke test of the Phase 0.1 skeleton: the installed package must be
importable and must expose the expected core version.
"""

import homeostatic_core


def test_package_imports_with_expected_version() -> None:
    """Проверяем, что пакет устанавливается и отдаёт ожидаемую версию."""
    assert homeostatic_core.__version__ == "0.1.0"
