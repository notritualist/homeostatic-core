"""/src/db_manager/db_manager.py

The main module for managing database configurations and schema initialization.
Handles loading configurations and ensuring schemas are ready for:
- PostgreSQL (relational database with migration support)
- Qdrant (vector database for agent embeddings)
"""

__version__ = "1.0.0"
__description__ = "Main module for database (PostgreSQL) operations"


import os
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import psycopg
import yaml
from psycopg import Connection

from db_manager.migrations.pg_migration_manager import PGMigrationManager
from homeostatic_core.errors import ConfigError


# Логгер для этого модуля
logger = logging.getLogger(__name__)


# ============================================================================
# === PostgreSQL ===
# ============================================================================

def _read_dotenv(path: Path) -> dict[str, str]:
    """Читает KEY=VALUE из .env без внешних зависимостей.

    Поддерживает: пустые строки, комментарии (# ...), export KEY=VALUE,
    пробелы вокруг ключа/значения, значения в одинарных/двойных кавычках,
    '#' внутри значения. Не поддерживает: многострочные значения, ${VAR},
    экранированные кавычки.
    """
    values: dict[str, str] = {}
    if not path.exists():
        return values

    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        if "=" not in line:
            continue

        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()

        # Если значение в кавычках, берём только содержимое до закрывающей кавычки.
        if value[:1] in ("'", '"'):
            quote = value[0]
            end = value.find(quote, 1)
            value = value[1:end] if end != -1 else value[1:]

        values[key] = value

    return values


def _resolve_database_password(config_data: dict) -> None:
    """Подставляет пароль из AGENT_DB_PASSWORD или .env вместо password_env."""
    database = config_data.get("database")
    if not isinstance(database, dict):
        return

    password_env = database.pop("password_env", None)
    if not password_env:
        # Обратная совместимость: в старом конфиге мог быть password напрямую.
        return

    password = os.environ.get(password_env)
    if not password:
        password = _read_dotenv(Path(__file__).parent.parent.parent / ".env").get(password_env)
    if not password:
        raise ConfigError(
            f"Database password is not set: export {password_env} or add it to .env"
        )

    database["password"] = password


def load_db_config(config_path: str | None = None) -> dict:
    """
    Loads the whole DB configuration from file (database + pgvector).
    Args:
        config_path: Path to configuration file (optional)
    Returns:
        dict: Full configuration dictionary
    Raises:
        FileNotFoundError: If configuration file not found
        Exception: On YAML parsing error
    """
    # Определяем путь к конфигу
    if config_path is None:
        config_file_path = Path(__file__).parent.parent.parent / "configs" / "postgres_config.yaml"

    else:
        config_file_path = Path(config_path)

    logger.debug(f"Loading DB configuration from: {config_file_path}")

    # Проверка существования файла
    if not config_file_path.exists():
        error_msg = f"Postgres configuration file not found: {config_file_path}"
        logger.error(error_msg)
        raise FileNotFoundError(error_msg)

    # Загрузка и парсинг YAML
    try:
        with config_file_path.open('r', encoding='utf-8') as f:
            config_data = yaml.safe_load(f) or {}
            _resolve_database_password(config_data)

        logger.info(f"DB configuration successfully loaded from: {config_file_path}")

        return config_data

    except Exception as e:
        logger.error(f"Error loading DB configuration: {e}")
        raise


def load_postgres_config(config_path: str | None = None) -> dict:
    """
    Loads Postgres DB configuration from file.
    Args:
        config_path: Path to configuration file (optional)
    Returns:
        dict: Dictionary with PostgreSQL connection settings
    """
    return load_db_config(config_path)["database"]


def load_pgvector_enabled(config_path: str | None = None) -> bool:
    """
    Loads the pgvector.enabled flag from the same DB configuration file.
    Args:
        config_path: Path to configuration file (optional)
    Returns:
        bool: True if the pgvector migration V009 must be applied
    """
    # Флага может не быть в старом конфиге: по умолчанию pgvector выключен
    config_data = load_db_config(config_path)
    enabled = bool((config_data.get("pgvector") or {}).get("enabled", False))
    logger.info(f"pgvector.enabled = {enabled}")
    return enabled


# === PostgreSQL ===
def ensure_postgres_schema_ready(
    postgres_config: dict | None = None,
    pgvector_enabled: bool | None = None,
    config_path: str | None = None,
) -> bool:
    """
    Ensures Postgres DB schema is up to date (all migrations applied)
    Args:
        postgres_config: PostgreSQL configuration (optional, will be loaded automatically)
        pgvector_enabled: Apply migration V009 (optional, loaded from config when None)
        config_path: Path to configuration file (optional)
    Returns:
        bool: True if schema is up to date, False if there are errors
    """
    try:
        if postgres_config is None:
            postgres_config = load_postgres_config(config_path)

        # Флаг §10.3: пока pgvector выключен, миграция V009 не применяется
        if pgvector_enabled is None:
            pgvector_enabled = load_pgvector_enabled(config_path)

        skipped_versions = () if pgvector_enabled else {"V009"}

        # Путь к миграциям относительно этого файла
        migrations_path = Path(__file__).parent / "migrations"
        migration_manager = PGMigrationManager(
            str(migrations_path),
            skipped_versions=skipped_versions,
        )
        logger.info("Checking Postgres DB schema up-to-date status...")

        result = migration_manager.ensure_schema_ready(postgres_config)

        if result:
            logger.info("Postgres DB migration schema check completed successfully")
        else:
            logger.error("Postgres DB migration schema check completed with errors")

        return result

    except Exception as e:
        logger.error(f"Critical error during DB migration schema check: {e}", exc_info=True)
        return False


class CoreDBManager:
    """Тонкий держатель конфига БД с context-manager connect().

    Не оборачивает миграции — ensure_postgres_schema_ready остаётся функцией.
    Нужен, чтобы StateStore/GenomeRegistry/TrainingLog/ArtifactStore
    не вызывали load_postgres_config() каждый сам.
    """

    def __init__(self, config_path: str | None = None):
        self.config = load_db_config(config_path)
        self.database = self.config["database"]
        self.pgvector_enabled = bool((self.config.get("pgvector") or {}).get("enabled", False))

    @contextmanager
    def connect(self) -> Iterator[Connection]:
        with psycopg.connect(**self.database) as conn:
            yield conn

    def ensure_schema_ready(self) -> bool:
        return ensure_postgres_schema_ready(
            self.database,
            pgvector_enabled=self.pgvector_enabled,
        )
