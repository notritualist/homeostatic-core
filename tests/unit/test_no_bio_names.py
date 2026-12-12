"""
tests/unit/test_no_bio_names.py

AST guard for the naming rule (§0.4): identifiers and string literals
inside src/ must use operational names only. Biological analogs are
allowed in comments and docstrings, so docstrings are skipped by the
visitor. Comments never reach the AST, therefore they are ignored too.
"""

import ast
import re
from pathlib import Path

# Корень исходников пакета: tests/unit/test_no_bio_names.py -> корень репозитория -> src.
SRC_ROOT = Path(__file__).resolve().parents[2] / "src"

# Запрещённые подстроки как целые слова. Регистр учитывается намеренно:
# так ловится и вариант с заглавной буквы в идентификаторе.
BIO_NAME_PATTERN = re.compile(
    r"\b(cortisol|dopamine|oxytocin|serotonin|noradrenaline|adrenaline|endorphin)\b"
)


class BioNameVisitor(ast.NodeVisitor):
    """Обходит AST и собирает все совпадения с запрещёнными словами.

    Проверяются имена (``ast.Name``), атрибуты (``ast.Attribute``),
    имена классов и функций, а также строковые литералы
    (``ast.Constant`` со строковым значением). Docstring модуля,
    класса или функции исключается: спекой разрешено использовать
    биологические аналоги именно там, где они несут дидактический смысл.
    """

    def __init__(self) -> None:
        # Список найденных совпадений: (номер строки, сам текст).
        self.hits: list[tuple[int, str]] = []
        # id() узлов-констант, которые являются docstring и не проверяются.
        self._docstring_nodes: set[int] = set()

    def _remember_docstring(
        self,
        node: ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef,
    ) -> None:
        """Запоминает узел docstring, чтобы пропустить его при обходе."""
        # get_docstring вернёт None, если первый оператор — не константа-строка.
        if ast.get_docstring(node, clean=False) is None:
            return
        first_statement = node.body[0]
        if isinstance(first_statement, ast.Expr) and isinstance(
            first_statement.value, ast.Constant
        ):
            self._docstring_nodes.add(id(first_statement.value))

    def _record(self, value: str, lineno: int) -> None:
        """Проверяет одну строку на запрещённые слова и копит совпадения."""
        if BIO_NAME_PATTERN.search(value):
            self.hits.append((lineno, value))

    def visit_Module(self, node: ast.Module) -> None:
        """Модуль: пропускаем его docstring и обходим содержимое."""
        self._remember_docstring(node)
        self.generic_visit(node)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        """Класс: имя класса — идентификатор, его тоже проверяем."""
        self._record(node.name, node.lineno)
        self._remember_docstring(node)
        self.generic_visit(node)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        """Функция: имя функции — идентификатор, его тоже проверяем."""
        self._record(node.name, node.lineno)
        self._remember_docstring(node)
        self.generic_visit(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        """Асинхронная функция: проверяется так же, как обычная."""
        self._record(node.name, node.lineno)
        self._remember_docstring(node)
        self.generic_visit(node)

    def visit_Name(self, node: ast.Name) -> None:
        """Использование имени переменной или функции."""
        self._record(node.id, node.lineno)
        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        """Обращение к атрибуту: проверяется само имя атрибута."""
        self._record(node.attr, node.lineno)
        self.generic_visit(node)

    def visit_Constant(self, node: ast.Constant) -> None:
        """Строковый литерал проверяется, если это не docstring."""
        if isinstance(node.value, str) and id(node) not in self._docstring_nodes:
            self._record(node.value, node.lineno)
        self.generic_visit(node)


def test_no_bio_names() -> None:
    """В коде нет биологических имён; в сообщении — файл, строка и текст."""
    violations: list[str] = []

    for path in sorted(SRC_ROOT.rglob("*.py")):
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(path))

        visitor = BioNameVisitor()
        visitor.visit(tree)

        relative_path = path.relative_to(SRC_ROOT.parent)
        for lineno, token in visitor.hits:
            violations.append(f"{relative_path}:{lineno}: {token}")

    assert not violations, (
        "Biological analog names found in identifiers or string literals:\n"
        + "\n".join(violations)
    )
