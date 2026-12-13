# homeostatic-core architecture

Current state: Phase 0, stage 0.10c complete — facade, daemon, demo, ArtifactStore. `HomeostaticCore` in `__init__.py` wires every component (genome→stores→shared HeuristicTransition→gains/modes/trust/coreg/valence→interoception→shield→controller→endogenous→FastLayer/MediumLayer/SlowLayer→LayerCoordinator→Daemon) behind a small public API: observe/tick/fast_tick/sleep_cycle, get_state/gains/valence/mode/prediction_errors, register_caregiver/notify_contact/notify_separation, start/stop, export_genome. tick(now_ts=None) = coreg.update→fast.tick→medium.tick (medium calls controller.tick itself — no double gain step; medium receives the fresh h2 from fast, not the stale store h). Lazy imports inside __init__ keep `import homeostatic_core` lightweight; db_config=None → a lightweight _InMemoryStateStore (no DB). ArtifactStore (V011) versions derived artifacts; rollback = a NEW version (max+1) carrying the target data, older rows are never deleted (is_active=FALSE). Daemon wraps LayerCoordinator (owns no threads). scripts/run_phase0_demo.py goes only through the facade. 12 new tests (5 facade + 7 ArtifactStore), 239 total. Package version 0.1.0. Stages 0.10d (integration tests) and 0.10e (7 Phase-0 ablations: A1/A4/A5/A6/A7/A9/A10, §15.1a/§15.4) are done. P0 fix "restart continues the loop" (§0.5): when a record exists, `HomeostaticCore.__init__` restores the WHOLE latest state — `_tick_counter` plus the separate coordinator tick counter (`LayerCoordinator.restore_tick`, daemon start/stop), `g_t` (`GainSystem(initial_gains=record.g)`), mode/hysteresis (`ModeSystem.restore`), `_last_F` (`RuleController.restore`), the separate PE channels (`pe_user`/`pe_world` → facade/controller/`MediumLayer.restore_pe`), medium sleep counters from `metadata.slept=True` (`MediumLayer.restore_sleep_counters`), co-regulation channels from V007 (`CoregulationManager.restore_from_log`) and `_I` from `metadata.internalization_detail`; restore writes nothing to history. `scripts/check_restart.py` prints PASS/FAIL for every restored element (manual and daemon paths). 377 passed + 5 xfailed.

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
│       ├── __init__.py            # Package + facade (0.10c): HomeostaticCore (component wiring, public API), _InMemoryStateStore, types; lazy imports; restart: restore from history (§0.5)
│       ├── version.py             # Core version 0.1.0 (synced with pyproject.toml)
│       ├── types.py               # Types: Action/Mode/Tier, StateVector h_t, GainVector g_t,
│       │                          #   Valence, PredictionError, CoreAction, Triplet, ShieldResult, SleepReport
│       ├── errors.py              # Exception hierarchy: CoreError and descendants
│       ├── state_store.py         # Append-only state history h_t/g_t (0.4)
│       ├── genome_registry.py     # Read-only genome registry (0.5–0.10c): three tiers, getters, get_setpoints(), validate(), export()
│       ├── invariants.py          # Eval-free checks (0.5/0.7): _OPS, check_all, is_viable, band_errors
│       ├── gains.py               # Gain system (0.7): 7-gain targets/step (§4.2), application (§4.3), GainStats
│       ├── valence.py             # Valence (0.7): compute() + replay_priority() (§5)
│       ├── modes.py               # Mode gate (0.7): hysteresis, immediate PROTECTION on violation, layer_schedule (§6), restore(mode, ticks)
│       ├── coregulation.py        # Co-regulation (0.8): channels, separation/trust, repair, internalization; restore_from_log/restore_internalization/internalization_detail (restart)
│       ├── predictor.py           # Action heuristic (0.9a): HeuristicTransition, predict(h,a,genome,F=0)
│       ├── viability_shield.py    # Hard gate (0.9a): check(h,a,gains,phase) -> ShieldResult
│       ├── fallback_policy.py     # Predictor-free fallback (0.9a): choose(h) -> Action
│       ├── trust_scorer.py        # Trust (0.9a): per-query-type weights {user,internet,model,self_probe}, pe_epsilon
│       ├── controller.py          # RuleController (0.9b/1.6.0): compute_F (§8.1), argmin G(a) with PE_world bonus (§8.2), separate PE (PE_world weighted by actual source internet/model), ε-greedy, tick(), positive reinforcement (avg_delta_plus from δ⁺), restore(last_F), coreg property
│       ├── calibration.py         # CalibrationTracker (0.9b): independent PE_user/PE_world EMA channels against external referents
│       ├── endogenous.py          # Endogenous activity (0.10a/0.10d): sleep triggers (full_sleep_due/micro_sleep_due §8.8), sleep cycles, update_sleep_pressure, replay by §5 priority, twitches (§4.3), prune/consolidate/recalibrate stubs
│       ├── artifact_store.py      # Derived-artifact versions (0.10c, V011): save_version/load_latest/load_at_version/rollback(new version, not DELETE)/list_versions
│       ├── daemon.py              # Daemon (0.10c): thin LayerCoordinator wrapper, start()/stop() delegate, owns no threads
│       ├── layers/                # Tick layers (0.10b): §0.6 split
│       │   ├── __init__.py        # Layer API: FastLayer, MediumLayer, SlowLayer, LayerCoordinator
│       │   ├── fast_layer.py      # FastLayer (0.10b): intero_* + margin + shield, NO store write
│       │   ├── medium_layer.py    # MediumLayer (0.10b/0.10d): F/gains/valence/mode/sp(accum)+sleep gate/relief, read+write store; restore_sleep_counters, internalization_detail in metadata
│       │   ├── slow_layer.py      # SlowLayer (0.10b/0.10d): reserved for slow maintenance (sleep moved to medium)
│       │   └── coordinator.py     # LayerCoordinator (0.10b): 3 daemon threads, fast_interval_ms(mode), restore_tick (restart)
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
│   ├── known_inert.py                  # registry of Phase-0 inert params (class A/B) + xfail(strict) (P1)
│   ├── unit/
│   │   ├── __init__.py
│   │   ├── test_smoke.py               # Installation and import smoke test
│   │   ├── test_types.py               # 21 unit tests for the data types
│   │   ├── test_db_manager.py          # 4 live PostgreSQL + 3 .env parser tests
│   │   ├── test_state_store.py         # 14 live PostgreSQL tests: write/read, rollback
│   │   ├── test_genome_registry.py     # 30 genome tests: YAML, Tier 0/2, validate, roundtrip
│   │   ├── test_no_bio_names.py        # AST guard for the naming rule (§0.4)
│   │   ├── test_interoception.py       # 24 items (17 functions + 7 scenarios), DB-free
│   │   ├── test_gains.py               # 23 gain tests: targets, step, application points, clipping, positive reinforcement
│   │   ├── test_valence.py             # 8 valence tests: compute + replay priority
│   │   ├── test_modes.py               # 11 mode tests: hysteresis, allowed actions, schedule
│   │   ├── test_coregulation.py        # 11 tests: channels, separation/trust, internalization
│   │   ├── test_heuristic_transition.py # 11 items: six actions, F-scaling, REFUSE, immutability
│   │   ├── test_viability_shield.py     # 9 tests: gate order, budget, threat, REFUSE/phase
│   │   ├── test_fallback.py             # 5 tests: wait/query_user, genome-driven thresholds
│   │   ├── test_trust_scorer.py         # 6 tests: per-query-type, discrete/continuous, clipping
│   │   ├── test_controller.py           # 17 tests: F, argmin G(a), ε-greedy, separate PE, PE_world bonus, cost order, tick, positive reinforcement
│   │   ├── test_calibration.py          # 9 tests: two channels, convergence, predictive goals, reset, external referent
│   │   ├── test_endogenous.py           # 14 tests: sleep_pressure §8.8, sleep triggers, micro/full, replay order, twitches, SleepReport
│   │   ├── test_layers.py               # 12 tests (0.10b/0.10d): split, store, AST imports, coordinator start/stop, coreg in medium loop, external PE
│   │   ├── test_artifact_store.py       # 7 tests (0.10c): save/load/latest/at_version, rollback=new version, list, monotonic (live PG)
│   │   ├── test_daemon.py               # 3 tests (0.10d): Daemon start/stop/is_running guard (DB-free, no threads)
│   │   ├── test_in_memory_store.py      # 9 tests (0.10d): in-memory store read_at/history/count/pe=None/debug-rollback
│   │   └── test_genome_params_effective.py # efficacy guard (P1): mutation ±20% over genome leaves, known_inert registry (DB-free)
│   ├── integration/
│   │   ├── __init__.py
│   │   ├── test_chi_proxy_removal.py    # 3 tests (P1): chi is not a Tier-0 proxy — chi=0 until Phase 3, PE divergence in metadata, channel asymmetry without PROTECTION (DB-free)
│   │   ├── test_facade.py               # 6 tests (0.10c/0.10d): facade tick/fast_tick/observe, medium-only, h2 from fast, PE no-leak (DB-free, mocks)
│   │   ├── test_phase0_diad.py          # 12 tests (0.10d): full pipeline, separation/repair, gating, PE recorded (1 live PG), predictive goals
│   │   └── test_restart.py              # 7 tests (0.5/P0, live PG): restart continues tick/g/mode/sleep/co-regulation, no history write
│   └── ablations/
│       ├── __init__.py
│       ├── harness.py                   # 7 Phase-0 ablations (baseline vs disabled): A1/A4/A5/A6/A7/A9/A10 + run_all()
│       └── test_ablations.py            # 7 pytest cases: each ablation shows the expected effect (§15.1a)
└── scripts/
    ├── check_substrate_availability.py  # Substrate pre-flight check (0.6a; manual, not pytest)
    ├── monitor_interoception.py         # Live interoception monitor (0.6b, real substrate)
    ├── run_phase0_demo.py               # Phase 0 demo (0.10c): through HomeostaticCore only (in-memory)
    ├── check_restart.py                 # Restart-continuity check (§0.5): manual + daemon paths, PASS/FAIL
    └── run_ablations.py                 # Phase-0 ablation CLI (0.10e, §15.4): PASS/FAIL table, exit 0/1

Personal directories (`docs/workbook/`, `ideas/`, `tasks/`, `interesting/`) and `.clinerules` are gitignored; they are not part of the tree or the package. The spec `docs/workbook/speka.md` is local (personal workbook) and is not committed.
