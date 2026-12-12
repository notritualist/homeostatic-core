# Development Log (Summary)

## 2026-12-12 — Phase 0, Stage 0.3 "Database manager"

- Added the shared PostgreSQL layer in `src/db_manager/`: `load_db_config`, `load_postgres_config`, `CoreDBManager`, `_read_dotenv`, `ensure_postgres_schema_ready`, and `PGMigrationManager`.
- Added migrations `V001..V011` with schema-qualified objects, detailed table/column comments, an `updated_at` trigger, and `HC_V...` journal versions.
- `V009` installs pgvector in `public` and uses `halfvec(2560)`; it is skipped while `pgvector.enabled: false`.
- Added `configs/postgres_config.yaml` with `password_env: AGENT_DB_PASSWORD`, `.env.example`, and `configs/docker-compose.yaml`.
- Added `tests/unit/test_db_manager.py`: 4 live PostgreSQL tests via `CoreDBManager` and 3 offline `.env` parser tests; DB tests fail when the database is unavailable (no skip).
- `pyproject.toml`: `db_manager*` is packaged and `*.sql` is included as package data.
- Verifications: `pytest tests/unit/test_db_manager.py -v` → `7 passed`; `pytest tests/ -q` → `30 passed`.
- Updated `docs/architect.md`, `docs/architect_ru.md`, `README.md`, `README_ru.md`, `docs/workbook/project.md`, `docs/workbook/speka.md`.

## 2026-12-12 — PostgreSQL driver replacement: psycopg2 → psycopg3

`psycopg2 2.9.13` was removed from the environment; `psycopg 3.3.10`, the native `psycopg-c 3.3.10` extension (`pip install "psycopg[c]"`), and `psycopg-pool 3.3.4` (ConnectionPool) were installed.

- `pyproject.toml`: the `postgres` extra is now `["psycopg[c]>=3.3.10", "psycopg-pool>=3.3.4"]`.
- No Python code changes: the driver is not imported anywhere in `src/` or `tests/` yet, and `db_manager/` stays a placeholder until stage 0.3.
- `ConnectionPool` from `psycopg_pool` is available immediately: no extra install is needed before stage 0.3.
- Verifications: `pytest tests/` → `23 passed`; `pip check` → `No broken requirements found`.

## 2026-12-12 — Phase 0, Stage 0.2 "Types"

Added the shared data types module `src/homeostatic_core/types.py` (types only, no logic).

- `Action`/`ACTIVE_ACTIONS`/`RESERVED_ACTIONS` (REFUSE is reserved only), `Mode`, `ValenceLabel` — string enums; `GenomeTier` — plain `Enum`.
- `StateVector` — 28 fields of groups A–E with §3 defaults, serialisation helpers, `__add__`/`__sub__`, `distance_to`, `clamp`, `field_names`, `group_of`, `max_intero`.
- `GainVector` — exactly 7 operational fields with §4 defaults, `clamp`, `field_names`.
- `Valence`, `PredictionError` (separate `pe_user`/`pe_world`), `CoreAction`, `Triplet` (with `pe_user`/`pe_world`), `ShieldResult`, `SleepReport.empty()`.
- Package `__init__.py` exports the key types: `from homeostatic_core import Action` works.
- Tests: `tests/unit/test_types.py` (21 tests) and the AST naming guard `tests/unit/test_no_bio_names.py` (§0.4).
- Updated `docs/architect.md`, `docs/architect_ru.md`.
- Verifications: `pytest tests/` → `23 passed`.

## 2026-12-12 — Phase 0, Stage 0.1 "Skeleton", Version 0.1.0

A minimal, installable framework for the `homeostatic-core` package has been created.

- Source code migrated to `src-layout`: `src/homeostatic_core/`.
- Created `version.py` (0.1.0), `__init__.py`, and `errors.py` (containing 6 exceptions).
- Stubs for `db_manager/migrations` and `interoception/drivers` have been moved into the package (currently empty).
- Configured `pyproject.toml`: setuptools, `src-layout`, dependencies (`pyyaml`, `psutil`), extras (`postgres` for `psycopg[c]`, originally `psycopg2`; `dev` for `pytest` and `pytest-cov`), and `testpaths` for `pytest`.
- Added a smoke test (1 test), `.gitkeep` files in `configs/` and `scripts/`, and included build/test artifacts in `.gitignore`.
- Created `docs/architect.md`, `docs/architect_ru.md`, `DEVLOG.md`, `CHANGELOG.md`, and `RELEASES.md`.
- Verifications: import check → `0.1.0`; `pytest` → `1 passed`.