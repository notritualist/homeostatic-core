# Development Log (Summary)

## 2026-12-12 — Phase 0, Stage 0.1 "Skeleton", Version 0.1.0

A minimal, installable framework for the `homeostatic-core` package has been created.

- Source code migrated to `src-layout`: `src/homeostatic_core/`.
- Created `version.py` (0.1.0), `__init__.py`, and `errors.py` (containing 6 exceptions).
- Stubs for `db_manager/migrations` and `interoception/drivers` have been moved into the package (currently empty).
- Configured `pyproject.toml`: setuptools, `src-layout`, dependencies (`pyyaml`, `psutil`), extras (`postgres` for `psycopg2`, `dev` for `pytest` and `pytest-cov`), and `testpaths` for `pytest`.
- Added a smoke test (1 test), `.gitkeep` files in `configs/` and `scripts/`, and included build/test artifacts in `.gitignore`.
- Created `docs/architect.md`, `docs/architect_ru.md`, `DEVLOG.md`, `CHANGELOG.md`, and `RELEASES.md`.
- Verifications: import check → `0.1.0`; `pytest` → `1 passed`.