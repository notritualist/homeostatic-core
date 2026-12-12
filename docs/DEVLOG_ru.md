# Журнал разработки (кратко)

## 2026-12-12 — Фаза 0, этап 0.4 «State Store»

- Добавлен `src/homeostatic_core/state_store.py`: `StateRecord` и `StateStore` — append-only история `hc_state_versions` (`write`, `read_latest`, `read_full_latest`, `read_at`, `history`, `by_valence`, `count`, `rollback`).
- `write` пишет `tick/h/g/F_t/valence/mode/pe_user/pe_world/event_type/metadata`; в обычном пути `parent_id` строится атомарным подзапросом внутри `INSERT`, для отката есть необязательный явный `parent_id`.
- `rollback`: в prod — `ReadOnlyError("rollback forbidden in production: history is irreversible")`; в debug — append-only откат (новая запись `event_type="rollback"`, `tick=tip.tick+1`, `parent_id=tip.id`, `metadata={"rolled_back_to", "previous_tip"}`), история не удаляется и не изменяется.
- `_row_to_record` собирает `Valence` (scalar+label) и `PredictionError` (pe_user+pe_world) из отдельных колонок; `by_valence` сравнивает по строковому значению метки.
- Тесты: `tests/unit/test_state_store.py` — 14 живых тестов PostgreSQL (фикстуры `store_prod`/`store_debug`, очистка таблицы через `TRUNCATE ... RESTART IDENTITY`).
- Спека §0.5 дополнена механизмом debug-отката; обновлены `docs/architect.md`, `docs/architect_ru.md`, `docs/workbook/project.md`, `docs/workbook/speka.md`.
- Проверки: `pytest tests/unit/test_state_store.py -v` → `14 passed`; `pytest tests/ -q` → `44 passed`.

## 2026-12-12 — Фаза 0, этап 0.3 «Менеджер БД»

- Общий слой PostgreSQL в `src/db_manager/`: `load_db_config`, `load_postgres_config`, `CoreDBManager`, `_read_dotenv`, `ensure_postgres_schema_ready`, `PGMigrationManager`.
- Миграции `V001..V011`: все объекты через схемы, подробные комментарии таблиц/колонок, триггер `updated_at`, версии журнала `HC_V...`.
- `V009` ставит pgvector в `public` и использует `halfvec(2560)`; пропускается при `pgvector.enabled: false`.
- Добавлены `configs/postgres_config.yaml` с `password_env: AGENT_DB_PASSWORD`, `.env.example` и `configs/docker-compose.yaml`.
- Добавлены `tests/unit/test_db_manager.py`: 4 живых теста PostgreSQL через `CoreDBManager` и 3 offline-теста парсера `.env`; DB-тесты падают при недоступной БД, без skip.
- `pyproject.toml`: `db_manager*` включён в пакет, `*.sql` — package data.
- Проверки: `pytest tests/unit/test_db_manager.py -v` → `7 passed`; `pytest tests/ -q` → `30 passed`.
- Обновлены `docs/architect.md`, `docs/architect_ru.md`, `README.md`, `README_ru.md`, `docs/workbook/project.md`, `docs/workbook/speka.md`.

## 2026-12-12 — Замена драйвера PostgreSQL: psycopg2 → psycopg3

`psycopg2 2.9.13` удалён из окружения, установлены `psycopg 3.3.10`, нативное расширение `psycopg-c 3.3.10` (`pip install "psycopg[c]"`) и `psycopg-pool 3.3.4` (ConnectionPool).

- `pyproject.toml`: extra `postgres` теперь `["psycopg[c]>=3.3.10", "psycopg-pool>=3.3.4"]`.
- Python-код не менялся: импортов драйвера в `src/` и `tests/` ещё нет, `db_manager/` остаётся заготовкой до этапа 0.3.
- `ConnectionPool` из `psycopg_pool` доступен сразу: отдельная установка перед этапом 0.3 не нужна.
- Проверки: `pytest tests/` → `23 passed`; `pip check` → `No broken requirements found`.

## 2026-12-12 — Фаза 0, этап 0.2 «Типы»

Добавлен модуль общих типов данных `src/homeostatic_core/types.py` (без логики).

- `Action`/`ACTIVE_ACTIONS`/`RESERVED_ACTIONS` (REFUSE только в зарезервированных), `Mode`, `ValenceLabel` — строковые enum'ы; `GenomeTier` — обычный Enum.
- `StateVector` — 28 полей групп A–E с дефолтами §3, методы сериализации, `__add__`/`__sub__`, `distance_to`, `clamp`, `field_names`, `group_of`, `max_intero`.
- `GainVector` — ровно 7 операционных полей с дефолтами §4, `clamp`, `field_names`.
- `Valence`, `PredictionError` (раздельные `pe_user`/`pe_world`), `CoreAction`, `Triplet` (с `pe_user`/`pe_world`), `ShieldResult`, `SleepReport.empty()`.
- `__init__.py` пакета экспортирует ключевые типы: работает `from homeostatic_core import Action`.
- Тесты: `tests/unit/test_types.py` (21 тест) и AST-тест `tests/unit/test_no_bio_names.py` (правило имён §0.4).
- Обновлены `docs/architect.md`, `docs/architect_ru.md`.
- Проверки: `pytest tests/` → `23 passed`.

## 2026-12-12 — Фаза 0, этап 0.1 «Скелет», версия 0.1.0

Сделан минимальный устанавливаемый каркас пакета homeostatic-core.

- Исходники переведены на src-layout: `src/homeostatic_core/`.
- Созданы `version.py` (0.1.0), `__init__.py` и `errors.py` (6 исключений).
- Заготовки `db_manager/migrations` и `interoception/drivers` перенесены внутрь пакета и оставлены пустыми.
- `pyproject.toml` настроен: setuptools, src-layout, зависимости `pyyaml`/`psutil`, extras `postgres` (сейчас `psycopg[c]`, изначально `psycopg2`) и `dev` (pytest, pytest-cov), `testpaths` для pytest.
- Добавлены smoke-тест (1 тест), `.gitkeep` в `configs/` и `scripts/`, артефакты сборки/тестов в `.gitignore`.
- Созданы `docs/architect.md`, `docs/architect_ru.md`, `DEVLOG.md`, `CHANGELOG.md`, `RELEASES.md`.
- Проверки: импорт → `0.1.0`; `pytest` → `1 passed`.
