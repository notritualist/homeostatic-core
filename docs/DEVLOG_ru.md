# Журнал разработки (кратко)

## 2026-12-12 — Фаза 0, этап 0.1 «Скелет», версия 0.1.0

Сделан минимальный устанавливаемый каркас пакета homeostatic-core.

- Исходники переведены на src-layout: `src/homeostatic_core/`.
- Созданы `version.py` (0.1.0), `__init__.py` и `errors.py` (6 исключений).
- Заготовки `db_manager/migrations` и `interoception/drivers` перенесены внутрь пакета и оставлены пустыми.
- `pyproject.toml` настроен: setuptools, src-layout, зависимости `pyyaml`/`psutil`, extras `postgres` (psycopg2) и `dev` (pytest, pytest-cov), `testpaths` для pytest.
- Добавлены smoke-тест (1 тест), `.gitkeep` в `configs/` и `scripts/`, артефакты сборки/тестов в `.gitignore`.
- Созданы `docs/architect.md`, `docs/architect_ru.md`, `DEVLOG.md`, `CHANGELOG.md`, `RELEASES.md`.
- Проверки: импорт → `0.1.0`; `pytest` → `1 passed`.
