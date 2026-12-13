"""
tests/unit/test_genome_params_consumed.py

AST guard: every Phase-0 genome parameter must be read by runtime code.

Mirrors the bio-name guard (``test_no_bio_names.py``) but checks the opposite
property: instead of forbidden words it verifies that each scalar *leaf* of
``genome.yaml`` is referenced as a string literal somewhere in ``src/`` OUTSIDE
``genome_registry.py`` (where the genome is parsed and validated, not consumed
by runtime logic).

Phase marking (hybrid): parameters listed in ``tier_1.phase_gate`` with a phase
value greater than ``CURRENT_PHASE`` are reserved for a future phase (Phase 1/2/3).
They must still be present in the genome (the genome is the full constitution and
the unit of inheritance for reproduction), but they are NOT required to be read
on the current phase. Everything else is a Phase-0 parameter and MUST be consumed
— a dead Phase-0 parameter silently drifts out of sync with the loop, and this
test makes that failure loud.

The scanned sections are those that hold *behavioural* scalar parameters. The
structural sections (``setpoints``, ``gain_bounds``, ``plasticity_windows``,
``invariants``, ``predictive_goals``, ``tier_2``) are skipped on purpose: their
leaves are syntax (min/max/init/tau/open/close/...), not behaviour parameters.
"""

import ast
from pathlib import Path
from typing import Any

import yaml

# tests/unit/test_genome_params_consumed.py -> корень репозитория -> src/
SRC_ROOT = Path(__file__).resolve().parents[2] / "src"
GENOME_PATH = SRC_ROOT / "homeostatic_core" / "configs" / "genome.yaml"

# Текущая фаза проекта. Параметры с phase_gate <= CURRENT_PHASE потребляются.
CURRENT_PHASE = 0

# Секции генома, содержащие ПОВЕДЕНЧЕСКИЕ скалярные параметры (листья).
# Ключ — (корень, имя секции). Порядок не важен.
PARAMETER_SECTIONS = (
    ("tier_1", "gain_coefficients"),
    ("tier_1", "viability"),
    ("tier_1", "valence"),
    ("tier_1", "modes"),
    ("tier_1", "controller"),
    ("tier_1", "trust"),
    ("tier_1", "layers"),
    ("tier_1", "endogenous"),
    ("tier_1", "yoked"),
    ("tier_1", "fallback"),
    ("tier_1", "prediction_error"),
    ("ontogeny", "internalization"),
    ("ontogeny", "llm_gate"),
)


def _iter_scalar_leaves(node: Any, prefix: str) -> list[tuple[str, str]]:
    """Возвращает [(полный_путь, имя_листа)] для скалярных/списочных значений.

    Рекурсивно спускается по словарям (``gain_coefficients`` и
    ``internalization`` — двухуровневые). Лист = значение, которое НЕ словарь
    (число, строка, bool, None или список). Для списка параметром считается
    имя ключа, а не элементы (например, ``yoked.seeds``).
    """
    leaves: list[tuple[str, str]] = []
    if not isinstance(node, dict):
        return leaves
    for key, value in node.items():
        path = f"{prefix}.{key}"
        if isinstance(value, dict):
            leaves.extend(_iter_scalar_leaves(value, path))
        else:
            leaves.append((path, str(key)))
    return leaves


def _collect_string_literals() -> set[str]:
    """Собирает все строковые литералы из ``src/**/*.py``, кроме реестра генома.

    ``genome_registry.py`` определяет/валидирует геном: его строки — это
    «определение» параметра, а не «потребление» runtime-логикой. Исключаем его,
    чтобы параметр, который только валидируется, но нигде не читается, всё равно
    был пойман как мёртвый.
    """
    literals: set[str] = set()
    for path in SRC_ROOT.rglob("*.py"):
        if path.name == "genome_registry.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                literals.add(node.value)
    return literals


def test_all_phase0_genome_params_are_consumed() -> None:
    """Каждый параметр генома Фазы 0 читается в src/ (вне genome_registry.py)."""
    with GENOME_PATH.open("r", encoding="utf-8") as stream:
        genome = yaml.safe_load(stream)

    tier_1 = genome.get("tier_1") or {}
    phase_gate: dict[str, int] = {
        str(path): int(phase)
        for path, phase in (tier_1.get("phase_gate") or {}).items()
    }

    literals = _collect_string_literals()

    missing: list[str] = []
    for section_root, section_name in PARAMETER_SECTIONS:
        root = genome.get(section_root)
        if not isinstance(root, dict):
            continue
        section = root.get(section_name)
        if section is None:
            continue
        for path, leaf in _iter_scalar_leaves(
            section, f"{section_root}.{section_name}"
        ):
            if phase_gate.get(path, 0) > CURRENT_PHASE:
                continue  # будущая фаза — потребление на Фазе 0 не требуется
            if leaf not in literals:
                missing.append(f"{path}  (leaf key {leaf!r})")

    assert not missing, (
        "Phase-0 genome parameters are never read by runtime code "
        "(dead config — consume them or mark them in tier_1.phase_gate):\n"
        + "\n".join(missing)
    )


def test_phase_gate_paths_reference_existing_leaves() -> None:
    """Каждый путь в phase_gate указывает на реально существующий лист генома.

    Защита от опечатки: путь-«призрак» в phase_gate скрыл бы настоящий мёртвый
    параметр (он бы считался «будущим», хотя его в геноме нет).
    """
    with GENOME_PATH.open("r", encoding="utf-8") as stream:
        genome = yaml.safe_load(stream)

    real_paths: set[str] = set()
    for section_root, section_name in PARAMETER_SECTIONS:
        root = genome.get(section_root)
        if not isinstance(root, dict):
            continue
        section = root.get(section_name)
        if section is None:
            continue
        for path, _leaf in _iter_scalar_leaves(
            section, f"{section_root}.{section_name}"
        ):
            real_paths.add(path)

    phase_gate = (genome.get("tier_1") or {}).get("phase_gate") or {}
    ghost = [path for path in phase_gate if path not in real_paths]

    assert not ghost, (
        "tier_1.phase_gate references non-existent genome leaves "
        "(typos would hide dead parameters):\n" + "\n".join(ghost)
    )
