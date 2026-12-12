# homeostatic-core architecture

Current state: Phase 0, stage 0.5 — read-only three-tier genome, eval-free invariants and append-only state history (package version 0.1.0). No loop logic yet.

homeostatic-core/
├── pyproject.toml                 # Package metadata, setuptools src-layout, pytest config
├── .env.example                   # AGENT_DB_PASSWORD template (.env is gitignored)
├── configs/
│   ├── postgres_config.yaml       # database + password_env
│   └── docker-compose.yaml        # Local pgvector/pgvector PostgreSQL container
├── src/
│   ├── db_manager/                # Shared PostgreSQL layer (reused by main-srv)
│   │   ├── __init__.py
│   │   ├── db_manager.py          # load_db_config, CoreDBManager,
│   │   │                          #   ensure_postgres_schema_ready
│   │   └── migrations/
│   │       ├── pg_migration_manager.py  # HC_V... journal + pending migrations
│   │       └── V001..V011.sql           # Schema, comments, trigger, pgvector V009
│   └── homeostatic_core/
│       ├── __init__.py            # Package entry point, exports __version__ and the shared types
│       ├── version.py             # Core version 0.1.0 (synced with pyproject.toml)
│       ├── types.py               # Data types: Action/Mode/Tier, StateVector h_t, GainVector g_t,
│       │                          #   Valence, PredictionError, CoreAction, Triplet, ShieldResult, SleepReport
│       ├── errors.py              # Exception hierarchy: CoreError and descendants
│       ├── state_store.py         # Append-only state history h_t/g_t (stage 0.4):
│       │                          #   write/read/history/by_valence, production rollback guard
│       ├── genome_registry.py     # Read-only genome registry (stage 0.5): three tiers,
│       │                          #   typed getters, one-shot load_yaml/load_from_db, save_to_db (V002), validate()
│       ├── invariants.py          # Eval-free Tier 0 checks (stage 0.5): _OPS, check_all, is_viable
│       ├── configs/
│       │   └── genome.yaml        # Core genome: Tier 0/1/2 + ontogeny (verbatim §10.2)
│       └── interoception/         # Real substrate sensors (placeholder, stage 0.6)
│           └── drivers/           # Sensor drivers (placeholder, stage 0.6)
├── tests/unit/test_smoke.py       # Installation and import smoke test
├── tests/unit/test_types.py       # 21 unit tests for the data types
├── tests/unit/test_db_manager.py  # 4 live PostgreSQL + 3 .env parser tests
├── tests/unit/test_state_store.py # 14 live PostgreSQL tests: write/read, parent chain, rollback
├── tests/unit/test_genome_registry.py # 30 genome tests: YAML, Tier 0/2, PE, validation, roundtrip
├── tests/unit/test_no_bio_names.py # AST guard for the naming rule (§0.4)
└── scripts/                       # Operational scripts (populated later)
