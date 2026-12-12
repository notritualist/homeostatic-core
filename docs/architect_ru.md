# Архитектура homeostatic-core

Текущее состояние: Фаза 0, этап 0.4 — менеджер PostgreSQL и append-only история состояния (версия пакета 0.1.0). Логики контура пока нет.

homeostatic-core/
├── pyproject.toml                 # Метаданные пакета, setuptools src-layout, конфиг pytest
├── .env.example                   # Шаблон AGENT_DB_PASSWORD (.env в .gitignore)
├── configs/
│   ├── postgres_config.yaml       # database + password_env
│   └── docker-compose.yaml        # Локальный контейнер pgvector/pgvector
├── src/
│   ├── db_manager/                # Общий слой PostgreSQL (переиспользуется main-srv)
│   │   ├── __init__.py
│   │   ├── db_manager.py          # load_db_config, CoreDBManager,
│   │   │                          #   ensure_postgres_schema_ready
│   │   └── migrations/
│   │       ├── pg_migration_manager.py  # Журнал HC_V... и применение миграций
│   │       └── V001..V011.sql           # Схема, комментарии, триггер, pgvector V009
│   └── homeostatic_core/
│       ├── __init__.py            # Точка входа пакета, экспортирует __version__ и типы
│       ├── version.py             # Версия ядра 0.1.0 (синхронизирована с pyproject.toml)
│       ├── types.py               # Типы данных: Action/Mode/Tier, StateVector h_t, GainVector g_t,
│       │                          #   Valence, PredictionError, CoreAction, Triplet, ShieldResult, SleepReport
│       ├── errors.py              # Иерархия исключений: CoreError и наследники
│       ├── state_store.py         # Append-only история версий h_t/g_t (0.4):
│       │                          #   write/read/history/by_valence, prod-гвард rollback
│       └── interoception/         # Реальные датчики субстрата (заготовка, этап 0.6)
│           └── drivers/           # Драйверы датчиков (заготовка, этап 0.6)
├── tests/unit/test_smoke.py       # Smoke-тест установки и импорта
├── tests/unit/test_types.py       # 21 unit-тест типов: дефолты, сериализация, clamp, группы
├── tests/unit/test_db_manager.py  # 4 живых теста PostgreSQL + 3 теста парсера .env
├── tests/unit/test_state_store.py # 14 живых тестов PostgreSQL: запись/чтение, parent_id, rollback
├── tests/unit/test_no_bio_names.py # AST-проверка правила имён (§0.4)
└── scripts/                       # Рабочие скрипты (появятся позже)
