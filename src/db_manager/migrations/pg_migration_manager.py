"""/src/db_manager/migrations/pg_migration_manager.py

The module manages PostgreSQL database schema migrations.
Handles tracking applied migrations, discovering pending SQL files, and applying them:
- maintaining the architect.schema_version journal table
- parsing SQL migration files and extracting descriptions
- ensuring the database structure matches the current agent version
"""

__version__ = "1.0.0"
__description__ = "Postgres DB migration module"


import re
import logging
import psycopg
from pathlib import Path
from typing import Iterable, List, LiteralString, Optional, cast
from dataclasses import dataclass
from datetime import datetime
from psycopg import Connection, sql
from homeostatic_core.version import __version__ as core_version


# Логгер для модуля
logger = logging.getLogger(__name__)


@dataclass
class MigrationRecord:
    """Модель записи миграций"""
    version: str
    description: str
    status: str
    applied_at: datetime
    agent_version: str


class PGMigrationManager:
    def __init__(self, migrations_path: str = "migrations", skipped_versions: Iterable[str] = ()):
        self.migrations_path = Path(migrations_path)
        self.agent_version = core_version
        # Префиксы имён файлов, которые нужно пропустить (например, V009 при pgvector.enabled: false)
        self.skipped_versions = tuple(skipped_versions)


    def get_applied_migrations(self, conn: Connection) -> List[MigrationRecord]:
        """Получает список уже примененных миграций Postgres"""
        cur = conn.cursor()
        try:
            cur.execute("""
                SELECT version, description, status, applied_at, agent_version
                FROM architect.schema_version 
                WHERE status = 'applied'
                ORDER BY version
            """)

            migrations = []
            result = cur.fetchall()
            if result:
                for row in result:
                    migrations.append(MigrationRecord(
                        version=row[0],
                        description=row[1],
                        status=row[2],
                        applied_at=row[3],
                        agent_version=row[4]
                    ))
            return migrations
        finally:
            cur.close()


    def get_pending_migrations(self, conn: Connection) -> List[Path]:
        """Находит миграции Postgres, которые еще не применены"""
        applied = {m.version for m in self.get_applied_migrations(conn)}
        pending = []

        if not self.migrations_path.exists():
            return pending

        for file_path in sorted(self.migrations_path.glob("*.sql")):
            version = self._extract_version(file_path.name)

            # Проверка applied — первая: уже применённое состояние главнее пропуска
            if version in applied:
                continue

            # Пропуск по префиксу имени файла: {"V009"} матчит V009_semantic_memory.sql
            if any(file_path.name.startswith(prefix) for prefix in self.skipped_versions):
                logger.info("skipping %s (in skipped_versions)", file_path.name)
                continue

            if version:
                pending.append(file_path)

        return pending


    def _extract_version(self, filename: str) -> Optional[str]:
        """Извлекает версию из имени файла с namespace ядра: V001_... -> HC_V001"""
        match = re.match(r"V?(\d+)_.*\.sql", filename)
        if match:
            number = match.group(1)
            # HC_ отделяет журнал ядра от журнала main-srv (там V001, V002, ...)
            return f"HC_V{number.zfill(3)}"
        return None


    def apply_migration(self, conn: Connection, migration_file: Path) -> bool:
        """Применяет одну миграцию"""
        version = self._extract_version(migration_file.name)
        if not version:
            logger.error(f"Invalid Postgres migration file name: {migration_file.name}")
            return False

        try:
            with open(migration_file, 'r', encoding='utf-8') as f:
                sql_content = f.read()

            # Извлекаем описание из комментариев SQL
            description = self._extract_description(sql_content)

            cur = conn.cursor()

            # Выполняем SQL миграции.
            # SQL берётся из доверенного файла миграции, а не из пользовательского ввода,
            # поэтому cast к LiteralString безопасен и нужен только для Pylance/psycopg-стабов.
            cur.execute(sql.SQL(cast(LiteralString, sql_content)))

            # Записываем в журнал миграций
            cur.execute("""
                INSERT INTO architect.schema_version 
                (version, description, status, agent_version)
                VALUES (%s, %s, 'applied', %s)
            """, (version, description, self.agent_version))

            conn.commit()
            logger.info(f"Postgres DB migration applied: {version} - {description}")
            return True

        except Exception as e:
            conn.rollback()
            logger.error(f"Failed to apply Postgres DB migration: {migration_file}: {e}")
            return False


    def _extract_description(self, sql_content: str) -> str:
        """Извлекает описание из комментариев файлов миграций SQL по полю -- Description:"""
        lines = sql_content.split('\n')
        for line in lines:
            if line.startswith('-- Description:'):
                return line.replace('-- Description:', '').strip()
        return "Migration`s description not found"


    def ensure_schema_ready(self, postgres_config: dict) -> bool:
        try:
            with psycopg.connect(**postgres_config) as conn:

                # Проверяем, существует ли таблица миграций Postgres
                if not self._check_migrations_table_exists(conn):
                    logger.info("First launch: creating base Postgres migration schema...")
                    self._create_initial_schema(conn)

                # Применяем pending миграции Postgres
                pending = self.get_pending_migrations(conn)
                if pending:
                    logger.info(f"Detected: {len(pending)} pending Postgres migrations")
                    for migration_file in pending:
                        if not self.apply_migration(conn, migration_file):
                            return False
                else:
                    logger.info("Postgres database structure matches migrations")

                return True

        except Exception as e:
            logger.error(f"Postgres DB migration error: {e}")
            return False


    def _check_migrations_table_exists(self, conn: Connection) -> bool:
        """Проверяет существование таблицы миграций в Postgres"""
        cur = conn.cursor()
        try:
            cur.execute("""
                SELECT EXISTS (
                    SELECT 1 FROM information_schema.tables 
                    WHERE table_schema = 'architect' 
                    AND table_name = 'schema_version'
                )
            """)
            result = cur.fetchone()
            return result[0] if result else False
        finally:
            cur.close()


    def _create_initial_schema(self, conn: Connection):
        """Создает начальную схему если БД Postgres пустая"""
        cur = conn.cursor()
        try:
            # Создаем схему architect если не существует
            cur.execute("CREATE SCHEMA IF NOT EXISTS architect")

            # Создаем таблицу миграций
            cur.execute("""
                CREATE TABLE architect.schema_version (
                    id UUID NOT NULL DEFAULT gen_random_uuid() PRIMARY KEY,
                    version VARCHAR(10) NOT NULL UNIQUE,
                    description TEXT NOT NULL,
                    status TEXT NOT NULL CHECK (status IN ('applied', 'rolled_back')),
                    applied_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                    agent_version TEXT NOT NULL
                )
            """)

            # Добавляем комментарии
            cur.execute("COMMENT ON TABLE architect.schema_version IS 'Journal table for tracking database schema migration history.'")
            cur.execute("COMMENT ON COLUMN architect.schema_version.id IS 'Unique identifier of the migration log row.'")
            cur.execute("COMMENT ON COLUMN architect.schema_version.version IS 'Migration version number (e.g., HC_V001, HC_V002). Used to determine application order.'")
            cur.execute("COMMENT ON COLUMN architect.schema_version.description IS 'Detailed description of changes made to the DB schema by this migration.'")
            cur.execute("COMMENT ON COLUMN architect.schema_version.status IS 'Current migration status: applied or rolled_back.'")
            cur.execute("COMMENT ON COLUMN architect.schema_version.applied_at IS 'Timestamp (UTC) of when the migration was applied or rolled back.'")
            cur.execute("COMMENT ON COLUMN architect.schema_version.agent_version IS 'Agent version (from pyproject.toml) at migration time.'")

            conn.commit()
            logger.info("Base Postgres migration table created")
        except Exception as e:
            conn.rollback()
            logger.error(f"Failed to create base Postgres migration table: {e}")
            raise
        finally:
            cur.close()
