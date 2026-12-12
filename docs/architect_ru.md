# Архитектура homeostatic-core

Текущее состояние: Фаза 0.1 — скелет (версия 0.1.0). Логики выполнения пока нет.

homeostatic-core/
├── pyproject.toml                 # Метаданные пакета, setuptools src-layout, конфиг pytest
├── src/homeostatic_core/
│   ├── __init__.py                # Точка входа пакета, экспортирует __version__
│   ├── version.py                 # Версия ядра 0.1.0 (синхронизирована с pyproject.toml)
│   ├── errors.py                  # Иерархия исключений: CoreError и наследники
│   ├── db_manager/                # Слой БД (заготовка, этап 0.3)
│   │   └── migrations/            # SQL-миграции (заготовка, этап 0.3)
│   └── interoception/             # Реальные датчики субстрата (заготовка, этап 0.6)
│       └── drivers/               # Драйверы датчиков (заготовка, этап 0.6)
├── tests/unit/test_smoke.py       # Smoke-тест установки и импорта
├── configs/                       # YAML-конфиги (появятся с этапа 0.5)
└── scripts/                       # Рабочие скрипты (появятся позже)
