# Архитектура homeostatic-core

Текущее состояние: Фаза 0, этап 0.6a — предполётная готовность субстрата: конфиг интероцепции `interoception_config.yaml` (servers/criticality/type_pattern/host/fallback), скрипт `check_substrate_availability.py` (ручной чек, не pytest) и `docs/hardware_requirements.md` (missing≠stale≠skipped, type_pattern по типу thermal-зоны). Пакет 0.1.0; логики контура пока нет.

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
│       ├── genome_registry.py     # Read-only реестр генома (0.5): три Tier, dataclass-геттеры,
│       │                          #   one-shot load_yaml/load_from_db, save_to_db в V002, validate()
│       ├── invariants.py          # Безопасная проверка Tier 0 без eval (0.5): _OPS, check_all, is_viable
│       ├── configs/
│       │   ├── genome.yaml        # Геном ядра: Tier 0/1/2 + ontogeny (дословно §10.2)
│       │   └── interoception_config.yaml  # Датчики субстрата (0.6a): servers, criticality, type_pattern, fallback
│       └── interoception/         # Реальные датчики субстрата (драйверы — этап 0.6b)
│           └── drivers/           # Драйверы датчиков (заготовка, этап 0.6b)
├── tests/unit/test_smoke.py       # Smoke-тест установки и импорта
├── tests/unit/test_types.py       # 21 unit-тест типов: дефолты, сериализация, clamp, группы
├── tests/unit/test_db_manager.py  # 4 живых теста PostgreSQL + 3 теста парсера .env
├── tests/unit/test_state_store.py # 14 живых тестов PostgreSQL: запись/чтение, parent_id, rollback
├── tests/unit/test_genome_registry.py # 30 тестов генома: YAML, Tier 0/2, PE, validation, roundtrip
├── tests/unit/test_no_bio_names.py # AST-проверка правила имён (§0.4)
├── scripts/
│   └── check_substrate_availability.py  # Предполётный чек субстрата (0.6a; ручной, не pytest)
└── docs/hardware_requirements.md  # Требования к субстрату (0.6a): датчики, modprobe, профили, fallback
