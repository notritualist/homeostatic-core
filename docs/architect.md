# homeostatic-core architecture

Current state: Phase 0, stage 0.2 — data types (package version 0.1.0). No runtime logic yet.

homeostatic-core/
├── pyproject.toml                 # Package metadata, setuptools src-layout, pytest config
├── src/homeostatic_core/
│   ├── __init__.py                # Package entry point, exports __version__ and the shared types
│   ├── version.py                 # Core version 0.1.0 (synced with pyproject.toml)
│   ├── types.py                   # Data types: Action/Mode/Tier, StateVector h_t, GainVector g_t,
│   │                              #   Valence, PredictionError, CoreAction, Triplet, ShieldResult, SleepReport
│   ├── errors.py                  # Exception hierarchy: CoreError and descendants
│   ├── db_manager/                # Database layer (placeholder, stage 0.3)
│   │   └── migrations/            # SQL migrations (placeholder, stage 0.3)
│   └── interoception/             # Real substrate sensors (placeholder, stage 0.6)
│       └── drivers/               # Sensor drivers (placeholder, stage 0.6)
├── tests/unit/test_smoke.py       # Installation and import smoke test
├── tests/unit/test_types.py       # 21 unit tests for the data types
├── tests/unit/test_no_bio_names.py # AST guard for the naming rule (§0.4)
├── configs/                       # YAML configs (populated from stage 0.5)
└── scripts/                       # Operational scripts (populated later)
