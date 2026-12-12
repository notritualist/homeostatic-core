# homeostatic-core architecture

Current state: Phase 0, stage 0.6 complete — interoception: drivers (thermal_zone/nvidia_smi/psutil/disk_await/http_probe/storage_health/process_uptime/instrumented), normalization, manager (aggregation over the active subset, fallback missing≠stale≠skipped, viability_margin §8.7), simulator and monitor; 24 tests (98 total, DB-free). Package version 0.1.0; no loop logic (gains/modes/valence) yet.

homeostatic-core/
├── pyproject.toml                 # Package metadata, setuptools src-layout, pytest
├── requirements.txt               # Pinned runtime dependencies (from .venv)
├── requirements-dev.txt           # Dev/test pins (pytest, pytest-cov)
├── .env.example                   # AGENT_DB_PASSWORD template (.env is gitignored)
├── .gitignore                     # Build/test ignores; /drivers/ = root JDBC jar dir
├── README.md / README_ru.md       # README (EN / RU)
├── LICENSE                        # PolyForm Noncommercial 1.0.0
├── configs/                       # Infrastructure configs (DB/docker)
│   ├── postgres_config.yaml       # database + password_env
│   └── docker-compose.yaml        # Local pgvector/pgvector PostgreSQL container
├── docs/
│   ├── architect.md               # Architecture tree (EN)
│   ├── architect_ru.md            # Architecture tree (RU)
│   ├── hardware_requirements.md   # Substrate requirements: sensors, modprobe, profiles, fallback
│   ├── CHANGELOG.md               # Change history
│   ├── DEVLOG.md / DEVLOG_ru.md   # Short dev log (EN / RU)
│   └── RELEASES.md                # Releases
├── src/
│   ├── db_manager/                # Shared PostgreSQL layer (reused by main-srv)
│   │   ├── __init__.py
│   │   ├── db_manager.py          # load_db_config, CoreDBManager, ensure_postgres_schema_ready
│   │   └── migrations/
│   │       ├── __init__.py
│   │       ├── pg_migration_manager.py  # HC_V... journal + pending migrations
│   │       └── V001..V011.sql           # Schema, comments, trigger, pgvector V009
│   └── homeostatic_core/
│       ├── __init__.py            # Package entry point, exports __version__ and types
│       ├── version.py             # Core version 0.1.0 (synced with pyproject.toml)
│       ├── types.py               # Types: Action/Mode/Tier, StateVector h_t, GainVector g_t,
│       │                          #   Valence, PredictionError, CoreAction, Triplet, ShieldResult, SleepReport
│       ├── errors.py              # Exception hierarchy: CoreError and descendants
│       ├── state_store.py         # Append-only state history h_t/g_t (0.4)
│       ├── genome_registry.py     # Read-only genome registry (0.5): three tiers, getters, validate()
│       ├── invariants.py          # Eval-free Tier 0 checks (0.5): _OPS, check_all, is_viable
│       ├── configs/
│       │   ├── genome.yaml        # Core genome: Tier 0/1/2 + ontogeny (verbatim §10.2)
│       │   └── interoception_config.yaml  # Sensors (0.6): servers, criticality, type_pattern, fallback
│       ├── interoception/         # Real substrate sensors (0.6)
│       │   ├── __init__.py        # Public API: normalize, InteroceptionManager, drivers
│       │   ├── manager.py         # InteroceptionManager: poll→normalize→aggregate→h_t, margin, time_fn
│       │   ├── normalizer.py      # normalize() per §9.2
│       │   └── drivers/
│       │       ├── __init__.py    # build_default_drivers(), DRIVER_NAMES, DRIVERS
│       │       ├── base.py        # SensorReading, BaseDriver
│       │       ├── thermal_zone.py     # CPU temp by type_pattern (re.fullmatch)
│       │       ├── nvidia_smi.py       # GPU: query/denominator_query (which/run injectable)
│       │       ├── psutil_driver.py    # cpu_percent / virtual_memory / disk_usage
│       │       ├── disk_await.py       # await by DELTA of /sys/block/<dev>/stat
│       │       ├── http_probe.py       # latency to health (endpoint null → missing)
│       │       ├── storage_health.py   # storage_risk (0.0 stub until 0.10b)
│       │       ├── process_uptime.py   # restart_pressure = uptime / interval
│       │       └── instrumented.py     # model_latency (llm_bridge, missing on 0.6b)
│       └── debug/                 # Debug-only helpers (not in production)
│           ├── __init__.py
│           └── substrate_simulator.py  # SubstrateSimulator: 7 scenarios + fake drivers
├── tests/
│   ├── __init__.py
│   └── unit/
│       ├── __init__.py
│       ├── test_smoke.py               # Installation and import smoke test
│       ├── test_types.py               # 21 unit tests for the data types
│       ├── test_db_manager.py          # 4 live PostgreSQL + 3 .env parser tests
│       ├── test_state_store.py         # 14 live PostgreSQL tests: write/read, rollback
│       ├── test_genome_registry.py     # 30 genome tests: YAML, Tier 0/2, validate, roundtrip
│       ├── test_no_bio_names.py        # AST guard for the naming rule (§0.4)
│       └── test_interoception.py       # 24 items (17 functions + 7 scenarios), DB-free
└── scripts/
    ├── check_substrate_availability.py  # Substrate pre-flight check (0.6a; manual, not pytest)
    └── monitor_interoception.py         # Live interoception monitor (0.6b, real substrate)

Personal directories (`docs/workbook/`, `ideas/`, `tasks/`, `interesting/`) and `.clinerules` are gitignored; they are not part of the tree or the package. The spec `docs/workbook/speka.md` is local (personal workbook) and is not committed.
