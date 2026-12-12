"""
tests/unit/test_db_manager.py

Tests for the Phase 0.3 database manager.
The live PostgreSQL tests use CoreDBManager and fail (do not skip) when the
database is unavailable. The .env parser tests are offline and always run.
"""

from pathlib import Path
from typing import Any, LiteralString

import pytest
from psycopg import Connection

from db_manager.db_manager import CoreDBManager, _read_dotenv


def _fetch_scalar(conn: Connection, sql: LiteralString) -> Any:
    """Возвращает первое значение запроса; падает, если строки нет."""
    row = conn.execute(sql).fetchone()
    assert row is not None, f"query returned no rows: {sql}"
    return row[0]


@pytest.fixture(scope="module")
def db_manager() -> CoreDBManager:
    """Создаёт CoreDBManager и гарантирует, что схема и миграции применены."""
    manager = CoreDBManager()
    assert manager.ensure_schema_ready(), (
        "PostgreSQL schema is not ready: check that the database is running "
        "and configs/postgres_config.yaml / .env are correct"
    )
    return manager


def test_migrations_create_tables(db_manager: CoreDBManager) -> None:
    """После миграций в схеме homeostatic_core есть все таблицы Фазы 0."""
    with db_manager.connect() as conn:
        rows = conn.execute("""
            SELECT tablename
            FROM pg_tables
            WHERE schemaname = 'homeostatic_core'
        """).fetchall()

    tables = {row[0] for row in rows}
    expected = {
        "hc_state_versions",
        "hc_genome_registry",
        "hc_genome_log",
        "hc_training_log",
        "hc_interoception_log",
        "hc_gain_log",
        "hc_coregulation_log",
        "hc_episodic_events",
        "hc_reproduction_log",
        "hc_artifact_versions",
    }
    assert expected <= tables


def test_migrations_idempotent(db_manager: CoreDBManager) -> None:
    """Повторный запуск миграций не добавляет новых записей в журнал."""
    with db_manager.connect() as conn:
        before = _fetch_scalar(conn, "SELECT count(*) FROM architect.schema_version")

    assert db_manager.ensure_schema_ready() is True

    with db_manager.connect() as conn:
        after = _fetch_scalar(conn, "SELECT count(*) FROM architect.schema_version")

    assert after == before


def test_v010_reproduction_log_created(db_manager: CoreDBManager) -> None:
    """Миграция HC_V010 создала таблицу hc_reproduction_log."""
    with db_manager.connect() as conn:
        exists = _fetch_scalar(
            conn,
            "SELECT to_regclass('homeostatic_core.hc_reproduction_log') IS NOT NULL",
        )

    assert exists is True


def test_v011_artifact_versions_created(db_manager: CoreDBManager) -> None:
    """Миграция HC_V011 создала таблицу hc_artifact_versions."""
    with db_manager.connect() as conn:
        exists = _fetch_scalar(
            conn,
            "SELECT to_regclass('homeostatic_core.hc_artifact_versions') IS NOT NULL",
        )

    assert exists is True


def test_dotenv_skips_comments_and_empty_lines(tmp_path: Path) -> None:
    """Парсер .env пропускает пустые строки и строки-комментарии."""
    env_path = tmp_path / ".env"
    env_path.write_text(
        "\n# comment\n\nAGENT_DB_PASSWORD=123\n",
        encoding="utf-8",
    )

    assert _read_dotenv(env_path) == {"AGENT_DB_PASSWORD": "123"}


def test_dotenv_handles_quotes_and_spaces(tmp_path: Path) -> None:
    """Парсер .env снимает кавычки и сохраняет пробелы/решётки внутри значения."""
    env_path = tmp_path / ".env"
    env_path.write_text(
        'A="pa ss"\nB=\'pa#ss\'\nC="pa#ss" # comment\n',
        encoding="utf-8",
    )

    assert _read_dotenv(env_path) == {
        "A": "pa ss",
        "B": "pa#ss",
        "C": "pa#ss",
    }


def test_dotenv_handles_export_and_hash_inside_value(tmp_path: Path) -> None:
    """Парсер .env понимает export и не режет # внутри значения."""
    env_path = tmp_path / ".env"
    env_path.write_text(
        "export AGENT_DB_PASSWORD=pa#ss\nBROKEN LINE\n",
        encoding="utf-8",
    )

    assert _read_dotenv(env_path) == {"AGENT_DB_PASSWORD": "pa#ss"}
