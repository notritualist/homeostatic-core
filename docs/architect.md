# homeostatic-core architecture

Current state: Phase 0, stage 0.10b complete — layers and coordinator. FastLayer (intero_* + viability_margin + shield only; it does NOT write to the store, so the history is not flooded with 200 ms records and the §5 replay window stays meaningful). MediumLayer (full cycle: controller.tick → valence → shield → sleep_pressure accumulation §8.8 with n_replayed=0 → append F_t/valence/gains/sp/mode/PE to the store; reads the last record for valence history; external PE only via record_prediction_errors, default (0,0), never None). SlowLayer (sleep_cycle + sleep_pressure relief with n_replayed=report.replayed>0, fills sleep_pressure_before/after). LayerCoordinator (three daemon fast/medium/slow threads over the store; fast_interval_ms(mode)=base/multiplier via GainSystem.get_fast_interval; stop() = Event + join(timeout=1.0)). Layers communicate only through the store (AST test forbids imports between layers). 11 new tests (227 total). Package version 0.1.0. Stage 0.10c (facade, daemon, demo, ArtifactStore) is next.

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
│       ├── genome_registry.py     # Read-only genome registry (0.5/0.7): three tiers, getters, get_setpoints(), validate()
│       ├── invariants.py          # Eval-free checks (0.5/0.7): _OPS, check_all, is_viable, band_errors
│       ├── gains.py               # Gain system (0.7): 7-gain targets/step (§4.2), application (§4.3), GainStats
│       ├── valence.py             # Valence (0.7): compute() + replay_priority() (§5)
│       ├── modes.py               # Mode gate (0.7): hysteresis, immediate PROTECTION on violation, layer_schedule (§6)
│       ├── coregulation.py        # Co-regulation (0.8): channels, separation/trust, repair, internalization
│       ├── predictor.py           # Action heuristic (0.9a): HeuristicTransition, predict(h,a,genome,F=0)
│       ├── viability_shield.py    # Hard gate (0.9a): check(h,a,gains,phase) -> ShieldResult
│       ├── fallback_policy.py     # Predictor-free fallback (0.9a): choose(h) -> Action
│       ├── trust_scorer.py        # Trust (0.9a): per-query-type weights {user,internet,model,self_probe}, pe_epsilon
│       ├── controller.py          # RuleController (0.9b): compute_F (§8.1), argmin G(a) with PE_world bonus (§8.2), separate PE, ε-greedy, tick()
│       ├── calibration.py         # CalibrationTracker (0.9b): independent PE_user/PE_world EMA channels against external referents
│       ├── endogenous.py          # Endogenous activity (0.10a): sleep cycles, update_sleep_pressure (§8.8), replay by §5 priority, twitches (§4.3), prune/consolidate/recalibrate stubs
│       ├── layers/                # Tick layers (0.10b): §0.6 split
│       │   ├── __init__.py        # Layer API: FastLayer, MediumLayer, SlowLayer, LayerCoordinator
│       │   ├── fast_layer.py      # FastLayer (0.10b): intero_* + margin + shield, NO store write
│       │   ├── medium_layer.py    # MediumLayer (0.10b): F/gains/valence/mode/sp(accum)/PE, read+write store
│       │   ├── slow_layer.py      # SlowLayer (0.10b): sleep_cycle + sp relief (n_replayed>0)
│       │   └── coordinator.py     # LayerCoordinator (0.10b): 3 daemon threads, fast_interval_ms(mode)
│       ├── configs/
│       │   ├── genome.yaml        # Core genome: Tier 0/1/2 + ontogeny (verbatim §10.2)
│       │   ├── interoception_config.yaml  # Sensors (0.6): servers, criticality, type_pattern, fallback
│       │   └── coregulation_config.yaml   # Co-regulation (0.8): caregivers, separation, proximity, trust, breach, repair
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
│           ├── substrate_simulator.py  # SubstrateSimulator: 7 scenarios + fake drivers
│           └── caregiver_simulator.py  # CaregiverSimulator (0.8): contact/separation/breach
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
│       ├── test_interoception.py       # 24 items (17 functions + 7 scenarios), DB-free
│       ├── test_gains.py               # 22 gain tests: targets, step, application points, clipping
│       ├── test_valence.py             # 8 valence tests: compute + replay priority
│       ├── test_modes.py               # 11 mode tests: hysteresis, allowed actions, schedule
│       ├── test_coregulation.py        # 11 tests: channels, separation/trust, internalization
│       ├── test_heuristic_transition.py # 11 items: six actions, F-scaling, REFUSE, immutability
│       ├── test_viability_shield.py     # 9 tests: gate order, budget, threat, REFUSE/phase
│       ├── test_fallback.py             # 5 tests: wait/query_user, genome-driven thresholds
│       ├── test_trust_scorer.py         # 6 tests: per-query-type, discrete/continuous, clipping
│       ├── test_controller.py           # 15 tests: F, argmin G(a), ε-greedy, separate PE, PE_world bonus, cost order, tick
│       ├── test_calibration.py          # 9 tests: two channels, convergence, predictive goals, reset, external referent
│       ├── test_endogenous.py           # 11 tests: sleep_pressure §8.8, micro/full, replay order, twitches, SleepReport
│       └── test_layers.py               # 11 tests (0.10b): fast/medium/slow split, store, AST imports, coordinator start/stop, external PE
└── scripts/
    ├── check_substrate_availability.py  # Substrate pre-flight check (0.6a; manual, not pytest)
    └── monitor_interoception.py         # Live interoception monitor (0.6b, real substrate)

Personal directories (`docs/workbook/`, `ideas/`, `tasks/`, `interesting/`) and `.clinerules` are gitignored; they are not part of the tree or the package. The spec `docs/workbook/speka.md` is local (personal workbook) and is not committed.
