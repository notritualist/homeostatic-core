# Архитектура homeostatic-core

Текущее состояние: Фаза 0, этап 0.2 — типы данных (версия пакета 0.1.0). Логики выполнения пока нет.

homeostatic-core/
├── pyproject.toml                 # Метаданные пакета, setuptools src-layout, конфиг pytest
├── src/homeostatic_core/
│   ├── __init__.py                # Точка входа пакета, экспортирует __version__ и типы
│   ├── version.py                 # Версия ядра 0.1.0 (синхронизирована с pyproject.toml)
│   ├── types.py                   # Типы данных: Action/Mode/Tier, StateVector h_t, GainVector g_t,
│   │                              #   Valence, PredictionError, CoreAction, Triplet, ShieldResult, SleepReport
│   ├── errors.py                  # Иерархия исключений: CoreError и наследники
│   ├── db_manager/                # Слой БД (заготовка, этап 0.3)
│   │   └── migrations/            # SQL-миграции (заготовка, этап 0.3)
│   └── interoception/             # Реальные датчики субстрата (заготовка, этап 0.6)
│       └── drivers/               # Драйверы датчиков (заготовка, этап 0.6)
├── tests/unit/test_smoke.py       # Smoke-тест установки и импорта
├── tests/unit/test_types.py       # 21 unit-тест типов: дефолты, сериализация, clamp, группы
├── tests/unit/test_no_bio_names.py # AST-проверка правила имён (§0.4)
├── configs/                       # YAML-конфиги (появятся с этапа 0.5)
└── scripts/                       # Рабочие скрипты (появятся позже)
