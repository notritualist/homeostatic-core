# Development Log (Summary)

## 2026-12-13 — Fix: restart restores the WHOLE latest state (coordinator + PE)

- **problem:** the P0 "restart continues the loop" restore covered only the facade `_tick_counter`, NOT the `LayerCoordinator._tick` counter (daemon `start()/stop()`), so in the background the medium layer appended `tick=1,…` instead of `record.tick+1`. Also the separate PE channels `pe_user`/`pe_world` (persisted in V001) were reset to `(0,0)` — facade, controller (PE bonus in G(a)) and medium layer.
- **`coordinator.py` (1.1.0):** `restore_tick(tick)` — thread-safe set of `_tick` to the last record tick.
- **`medium_layer.py` (1.9.0):** `restore_pe(pe)` — the next medium write carries the restored PE, not 0.
- **`__init__.py` `_restore_from_record`:** calls `self._coordinator.restore_tick(record.tick)` and restores PE (`self._pe = record.pe`, `controller.record_prediction_error`, `medium.restore_pe`).
- **`scripts/check_restart.py`:** console check (§0.5) — manual path (10 ticks → restart → `tick=11`, g/mode/F/PE match) and daemon path (coordinator counter + continuation), PASS/FAIL per element.
- **tests:** `test_layers::test_coordinator_restore_tick`, `test_layers::test_medium_restore_pe`, `test_restart::test_restart_restores_coordinator_tick`, `test_restart::test_restart_restores_pe_channels`. Checks: `pytest tests/` → **377 passed, 5 xfailed**; `python scripts/check_restart.py` → RESULT: PASS.
- **left unrestored on purpose (§0.5):** trust/calibration/predictor — derived artifacts (artifact_store, Part 2b); `_delta_plus_window`, `_prev_sigma_mean`, `_last_prediction`, `_last_h`, `ticks_in_current` — transient counters/predictors.



## 2026-12-13 — Fix: calibration closed on both channels + world weighted by actual source

- **problem (observational arc §8.3):** the separate calibration was split at the write level but closed into the loop only on the world channel: `kappa_calibration = get_calibration_error_world()`. The user EMA (`get_calibration_error_user`) was read only in `get_calibration_errors()` → `pe_user_smoothing` inert. Also `observe(source="internet")` updated `trust["internet"]`, while PE_world and `compute_F` hardcoded `trust.get("model")` → the `internet` channel was write-only (`initial_internet` dead).
- **`__init__.py` (facade):** `target_kappa = max(err_user, err_world)` — the worst channel drives the urge to check (§15.2: both calibration metrics target < 0.10). The user EMA is now closed into the loop.
- **`controller.py` (1.6.0):** `compute_prediction_errors(..., world_source="model")` — PE_world is weighted by `trust[world_source]` (internet/model), not hardcoded "model". **`medium_layer.py` (1.8.0):** `record_prediction_errors(..., world_source="model")` forwards the source. **`observe()`:** `world_source = "model" if source == "user" else source`.
- **`tests/known_inert.py`:** removed `pe_user_smoothing` and `initial_internet` (class A closed). **`test_genome_params_effective.py`:** new `trust_internet` scenario (one internet observation with an empty prediction → trust = initial → scales PE_world). **`harness.py` (A10):** `collapsed(...)` accepts `world_source`.
- **tests:** `test_facade::test_kappa_reflects_worst_calibration_channel`, `test_controller::test_pe_world_uses_actual_world_source`. Checks: `pytest tests/` → **373 passed, 5 xfailed**.
- **left on purpose:** the `sigma_world → "model"` F mapping (`_EPISTEMIC_SOURCE_CHANNEL`) is untouched: `sigma_world` is a single field reduced by both CALL_MODEL and CALL_INTERNET; per-source tracking is not needed (the spec treats "world" as one channel, §8.1 q(i)=world).


## 2026-12-13 — Ontogeny: per-variable support in probe actions (a third of ontogeny)

- **problem:** `sigma_self/world.{initial,target}_support` were inert: support scaled only QUERY_USER, while SELF_PROBE/SAFE_PROBE/CALL_MODEL/CALL_INTERNET reduced `sigma_*` by FIXED amounts with no support multiplier. `_I` meanwhile grew for all three variables via `advance_internalization`, so autonomy rose only in "ask the user" — "probe self" and "check world" never became autonomous (effect did not shrink with experience). `regulatory_support(variable)` (per-variable `_I`) was never called from the live loop.
- **`predictor.py` (1.1.0):** `predict(..., support: Callable[[str], float] | None)`. SELF_PROBE/SAFE_PROBE scale sigma_self by `support("sigma_self")`, CALL_MODEL/CALL_INTERNET scale sigma_world by `support("sigma_world")`, symmetrically to QUERY_USER. Fallback (`support=None`) is the inline formula over the aggregate `h.coreg_internalization` (module `_inline_support`). `sigma_meta` stays fixed (no internalization variable in the genome).
- **`controller.py` (1.5.0):** `expected_free_energy` passes `support=self._coreg.regulatory_support` (per-variable `_I[variable]`, §8.6). **`medium_layer.py` (1.7.0):** same for `predicted_next` / efferent closure.
- **`harness.py`:** `_NullCoreg.regulatory_support → 1.0` (A6 co-reg-off keeps nominal probe effects). **`known_inert.py`:** removed 4 entries `sigma_self/world.{initial,target}_support`.
- **checks:** `pytest tests/` → **369 passed, 7 xfailed**; `-k support` → 6 passed (the 4 previously-inert params are now effective); ablations → 7 passed. Live: I=0 → effects 0.040/0.085, I=1 → 0.015/0.025 (probe effect shrinks with internalization).


## 2026-12-13 — P1: genome parameter efficacy guard

- **problem:** `test_genome_params_consumed` only checks that a string literal is present; `b2` is read but multiplied by `r_policy=0.0` → no effect, test still green (false "consumed").
- **`tests/unit/test_genome_params_effective.py` (new):** mutation guard — for every Phase-0 **numeric** leaf, ±20% (linked leaves together), fixed scenarios (healthy+observations, soft/threshold PROTECTION, real `InteroceptionManager`+`SubstrateSimulator`, budget/sleep/separation/varying substrate), extended metric vector (TV of actions/modes/valence; F/sp/threat/dreams/confidence; PE channels, calibration, internalization). `layers.*` — a dedicated direct `fast_interval_ms` test. Runtime ≤10s (YAML cache via `CSafeLoader`, early exit on first effect).
- **`tests/known_inert.py` (new):** registry of inert params with a triage class (A — wiring defect; B — scenario gap). The test xfails them with `strict=True` (debt guard: once wired, XPASS→FAIL).
- **false STABILITY attractor (Ashby) — fixed via (d):** aggregate E_band<0.15 with ONE essential variable out of band (`sigma_user=0.9`, ρ=0.09) held STABILITY, where `query_user` is unavailable → the variable stuck (measured: σ=0.90, F=0.099). New `tier_1.modes.exploration_unresolved_ticks: 50` + a `ModeSystem` counter (`any(ρ>0)`) forces EXPLORATION; `metadata.unresolved` for audit.
- **g2 (b1/b2/b3) → class D** (phase_gate 1; consumers `θ_act`/`η_policy` are Phase 1/2; b1 `avg_delta_plus` is a Phase-1 prep).
- **g3 (c1/S_ref) — wired** (`observe()` doubles α_obs when arousal>0.7, §4.3). With g4-dwell, `c1` became alive (g3→ĝ⁴→dwell); `S_ref` is class B.
- **g4 (d1/d2) — FIXED via variant A:** `dwell = max(min_dwell_ticks, 1+⌊10·g4⌋)`, enabled AFTER (d).
- **other class A:** `pe_calibration_window`, `initial_internet`, `separation_repair_threshold`, `pe_user_smoothing`, `sigma_self/world.{initial,target}_support` (`regulatory_support` never called).
- **class B:** `S_ref`, `lambda_affiliation`, `micro_sleep_force_delta` — need a dedicated deterministic scenario.
- **criterion #24 tightened:** `final_F<0.01` AND no setpoint out of band at the end (healthy dyad: F=0.0, out={}).
- **`genome.yaml`:** `phase_gate` b1/b2/b3→1, `max_candidates→2`; `modes.exploration_unresolved_ticks: 50`.
- **tests:** `pytest tests/` → **363 passed, 11 xfailed**; new file — **53 passed, 11 xfailed** in ~9.4s.
- **A4 caveat:** the "freeze all gains" ablation passes on g1/g5/g6/g7 and does not verify the causality of individual axes.
- **not done:** `S_ref`/`lambda_affiliation`/`micro_sleep_force_delta` — class B (need a scenario); A4 split — separate stage.

## 2026-12-13 — P1: chi_contradictions removed from Tier 0 (Phase 3)

- **problem:** `chi = |PE_world − PE_user|` was written by the observational arc; legitimate channel asymmetry (user≈0.05, world≈0.95 → chi≈0.90 > 0.80) falsely tripped the Tier-0 `coherence_ceiling` → PROTECTION + valence −1.
- **`__init__.py`:** `observe()` writes only `kappa_calibration`; `_pending_chi` removed; `tick()` applies only kappa to `h`; `chi_contradictions` stays 0.0 (in band), chi restore removed.
- **`medium_layer.py` (1.6.0):** `metadata.pe_channel_divergence = |PE_world − PE_user|` — a derivative in the log (not a setpoint, not Tier 0).
- **`genome.yaml`:** `coherence_ceiling` kept but marked inert until Phase 3 (chi is written by `contradiction_tracker`).
- **spec §3:** "Who writes chi_contradictions" (Phase 3, like `proprio_*` in Phase 0), `pe_channel_divergence` in group F, a §0.6 paragraph.
- **tests:** `test_state_coverage` — chi moved to phase exclusions (25 → 24); new `test_chi_proxy_removal.py` (3: chi=0, PE divergence in metadata, asymmetry 0.05/0.95 → 0 PROTECTION). Checks: `pytest tests/ -q` → **306 passed**.

## 2026-12-13 — P0: outcome provenance on the medium tick (heuristic surrogate)

- **problem:** §8.3 `h_next = HeuristicTransition.predict(h,a)` is the same prediction used in `G(a)`, so outcome ≡ prediction: `ownership_error ≡ 0` and the Phase 1.5 yoked criterion passes trivially (proves structure, not authorship).
- **`medium_layer.py` (1.4.0):** metadata now carries the outcome provenance — `outcome_source="heuristic_surrogate"`, `efferent_fields` (the four `sigma_*`, `_EFFERENT_FIELDS` constant), `exogenous_fields` (changed non-efferent fields from sensors/`coreg`/`observe`, = diff of input `h` and `prev_h`). The efferent arc itself is unchanged.
- **spec:** §8.3 "Surrogate limitation" paragraph; §0.6 — new metadata keys; phase 1.5 step 8 — `val` must not contain `outcome_source="heuristic_surrogate"` (surrogate goes to train only + a separate report).
- **tests:** `test_layers` (+3: `outcome_source`, `efferent_fields`, `exogenous excludes sigma`). Checks: `pytest tests/ -q` → **296 passed**; live `HomeostaticCore` → exogenous `["intero_cpu_temp","kappa_calibration","chi_contradictions","coreg_internalization"]`.
- **deferred:** the real outcome is Phase 2 (adapter/observational arc), untouched.


## 2026-12-13 — Stage 0.10e: Phase-0 ablations (A1/A4/A5/A6/A7/A9/A10) + infrastructure

- **why:** §15.3 requires "all 11 ablations produce the expected effect"; before this stage there were no ablations. Implemented the 7 of 11 that are feasible without Phase 1.
- **`tests/ablations/harness.py`:** shared harness — `AblationResult`, `ablation_a1..a10()`, `run_all()`; each ablation = baseline vs disabled mechanism on one scenario (substitutions: constant store, frozen gains, shuffled replay, null co-regulation, "all ok" interoception, paused micro-sleep, unified PE).
- **`tests/ablations/test_ablations.py`:** 7 pytest cases. **`scripts/run_ablations.py`:** skeptic CLI, PASS/FAIL + exit 0/1.
- **spec:** §15.1a (7-ablation matrix), §15.4 (infrastructure/methodology), criterion #25, step 0.10e in PART XI; `architect_ru`/`architect` trees updated.
- **deferred:** A2/A3/A3b/A11 (need Phase-1 models), A8 (long sp accumulation in STABILITY).
- **"real core" check:** `_build_core()` assembles the real `HomeostaticCore` — all production components (`GainSystem`, `ModeSystem`, `TrustScorer`, `CoregulationManager`, `ValenceComputer`, `RuleController`, `ViabilityShield`, `HeuristicTransition`, `EndogenousActivity`, layers, `LayerCoordinator`) are `real=True`; baseline = live mechanism, ablation = the same loop with exactly one mechanism disabled. A6: real coreg → `sep=1.0/repair/PROTECTION`, `_NullCoreg` → `sep=0/repair=False/PROTECTION=False`. Only interoception is mocked (deterministic substrate) and the in-memory store is used (no PG); real sensors/PG are covered by separate tests.
- Checks: `pytest tests/ablations/ -q` → **7 passed**; `python scripts/run_ablations.py` → **7/7 PASS**; `pytest tests/ -q` → **293 passed**.

## 2026-12-13 — Fix: observational arc (kappa/chi), internalization in-loop, phase_gate + two coverage tests

- **kappa/chi observational arc (§8.3):** the `__init__.py` facade derives `kappa_calibration` (world calibration error from `CalibrationTracker`) and `chi_contradictions` (PE user/world mismatch) from `observe()` external referents (EMA `α = min(1, alpha_observation·g1)`) and applies them to `h` on the next medium tick. Both fields are no longer dead; `alpha_observation` is now consumed.
- **internalization in-loop (§8.6):** `tick()` calls `coreg.advance_internalization` on mean-sigma reduction (δΣ>0), so `coreg_internalization` actually grows (it was stuck at 0 — the method was never called from the loop).
- **viability consumed:** `knee`/`danger_norm` from `get_viability_params()` now feed `InteroceptionManager` (§8.7); the section is read by runtime, not only tests.
- **`tau_confidence`:** controller 1.3.0 scales action confidence as `1/(1+τ·G)` (was assigned to an unused field).
- **phase_gate (hybrid):** genome_registry 1.6.0 validates + exposes `tier_1.phase_gate`; future params (`yoked.*`, `llm_gate.*`, `lambda_blend_*`/`llm_*`, `twitch_magnitude`, `prune_threshold`, `viability.budget_floor`/`budget_band_min`) stay in the full genome (unit of inheritance) but are phase-marked; Phase-0 params must be consumed.
- **tests:** `tests/unit/test_genome_params_consumed.py` (AST: every Phase-0 genome leaf is read in `src/` outside `genome_registry.py`; ghost phase_gate paths caught) + `tests/integration/test_state_coverage.py` (500 ticks, time-varying substrate + observations; all 25 non-gated `h` fields change; Phase 1/2 fields excluded).
- Checks: `pytest tests/ -q` → 286 passed.

## 2026-12-13 — Fix: closed 4 gaps (band_entry, storage_risk, w_source/calibration, g7 in twitches)

- **band_entry:** `medium_layer.py` (1.3.0) computes valence AFTER efferent closure; `_band_entry_occurred(prev_h, h_next)` adds +0.2 when a variable enters its band (`band_entry_bonus` is no longer dead).
- **storage_risk:** `storage_health.py` (2.0.0) — real write_probe (read-probe of the append-only `hc_state_versions`) when a `db` is injected; no DB → missing → hold_last 0.0; failure → error/risk 1.0 (PROTECTION). The Tier-0 `storage_integrity` invariant is no longer inert. `wal_lag`/`checksum_sample` deferred to phase 1+.
- **w_source + calibration:** `compute_F(h, gains, trust)` (controller 1.2.0) weights epistemic fields by the source channel; `CalibrationTracker` is wired into the facade (fed from `observe()` via the observed channel only); `kappa_calibration` stays 0.0 in phase 0 (external referent is phase 1).
- **g7 in twitches:** `endogenous.py` (1.2.0) `_twitches(g7)` uses the live `exploration_gain`; the duplicate `GainSystem.get_twitch_count` was removed (gains 1.1.0).
- Spec/devlog: stale "0.10b" promises corrected; real deferrals marked phase 1/1.3.
- Checks: `pytest tests/ -q` → 283 passed.

## 2026-12-13 — Fix: positive reinforcement via avg_delta_plus (δ⁺ from F history)

- **Problem:** `RuleController.tick` hard-coded `avg_delta_plus=0.0, r_policy=0.0`, so `ĝ² = 1 − 0.7·g5`: `action_precision` only dropped with threat and never grew on success; `b1=1.20, b2=0.50` were never consumed.
- `controller.py` (1.1.0): δ⁺ = max(0, F_{t-1} − F_t) is computed in `tick` before `_last_F` is updated; a 30-tick window average (`deque`) feeds `GainStats.avg_delta_plus`. `r_policy` stays a 0.0 stub until Phase 1.
- `gains.py`: `avg_delta_plus`/module docstrings updated (no longer a stub); `compute_targets` unchanged.
- Tests: `test_gains` (+`test_action_precision_rises_with_positive_reinforcement`), `test_controller` (+`test_positive_reinforcement_raises_action_precision`). Checks: `pytest tests -q` → 278 passed.


## 2026-12-13 — Fix: efferent arc closed (group C no longer frozen at defaults)

- **Problem (review):** group C (`sigma_self/user/world`, `kappa_calibration`, `sigma_meta`, `chi_contradictions`) and group E were written by nobody: fast writes only `intero_*`/`viability_margin`, `coreg.update` writes `coreg_*`, medium only `sleep_pressure`; the action effect from `HeuristicTransition.predict` went only into `metadata.predicted_next`. With `sigma`/`kappa` defaults out of band `E_band≈0.39>0.15` → permanent EXPLORATION, F floor≈1.83, g7≈0.18, ΔF≈0 → NEUTRAL. Actions chosen to reduce uncertainty never reduced it — the efferent arc was open ("Sisyphus").
- `types.py`: `kappa_calibration` default `0.5` → `0.0` (in band; rises only on real external `|conf−acc|` in Phase 1).
- `medium_layer.py` (1.2.0): efferent closure (§8.3) on the medium tick — the executed (post-shield) action's effect is applied to the real `h`: the four `sigma_*` only (not `coreg_separation`/`budget`/`sleep_pressure` — they have their own modules). C/E floored at band minima (`max(h, band.min)`), not clamped on top (high sigma is a legitimate prior, lowered by actions).
- Spec §0.6/§3/§8.3/§15 updated: two arcs of §8.3 (efferent from 0.10 + observation Phase 1+), a convergence invariant, criterion 24.
- Tests: `test_layers` (+2: SELF_PROBE efferent effect; separation not reset), `test_controller` (+`test_F_nonzero_on_default_state`), `test_phase0_diad` (+`test_stability_reached_at_rest`: 1000 ticks of a healthy dyad → boot-F>0, F↓≈0, STABILITY dominant, 0 PROTECTION). `test_types` kappa default → 0.0.
- Checks: `pytest tests/ -q` → 276 passed. Demo run: boot F 0.23 → final ≈0.001, STABILITY 500/500 at the end.


## 2026-12-13 — Fix: sleep is gated by sleep_pressure triggers, not the slow timer

- **Problem:** the four §8.8 triggers (`sleep_pressure_trigger`, `micro_sleep_pressure_trigger`, `micro_sleep_interval_ticks`, `micro_sleep_force_delta`) were declared in the genome but never read, while the slow layer called `sleep_cycle` unconditionally every 600 s. In STABILITY 300 medium ticks accumulate only ≈0.027 while full sleep relieves 0.75 → sp never reached 0.55; the sleep homeostat was inert by arithmetic.
- `endogenous.py` (1.1.0): reads all four triggers; adds pure predicates `full_sleep_due(sp)` and `micro_sleep_due(sp, ticks_since_last, sp_delta_since_last)`.
- `medium_layer.py` (1.1.0): gates sleep on every medium tick (the interval is counted in medium ticks, not wall-clock): full by `sleep_pressure_trigger`; micro by `micro_sleep_pressure_trigger` OR (interval 500 + accumulation ≥ `micro_sleep_force_delta`). When it fires, `sleep_cycle` runs and sp is relieved by the same §8.8 formula; `metadata.slept/sleep_mode/sleep_replayed/sleep_twitches/sleep_pressure_*` keep sleeps auditable.
- `slow_layer.py` (2.0.0): no longer runs sleep, returns an empty `SleepReport`; reserved for slow maintenance (phase 1+ models/artifacts).
- `genome_registry.py` (1.5.0): `_REQUIRED_ENDOGENOUS` lists every consumed key (including `sleep_pressure_trigger`); validates `0 < sleep_pressure_trigger < micro_sleep_pressure_trigger < 1`, `interval > 0`, `force_delta > 0`.
- `__init__.py`: manual `sleep_cycle()` stays forced (sleep + relief + `event_type="sleep"` write); the demo prints `sp before/after`.
- Spec §6/§8.8/§15.1/§15.2 and the 0.10a/0.10b blocks updated; the balance table is corrected (STABILITY +0.045/500 → 0.55 in ~6111 ticks; PROTECTION +0.105 − 0.15 = −0.045).
- Tests: `test_endogenous` (+3 predicate tests), `test_layers` (medium gating + slow no-op), `test_phase0_diad::test_protection_does_not_starve_memory` rewritten for autonomous gating. Checks: `pytest tests/ -q` → 272 passed; `run_phase0_demo.py` → demo complete (`sp 0.0024->0.0000`).

## 2026-12-13 — Fix: medium-tick action persisted in state history (V001 metadata)

- `CoreAction` gains `was_explore: bool = False` (`to_dict`/`from_dict`); `RuleController.choose` sets `was_explore=True` in the epsilon-greedy branch.
- `MediumLayer.tick` now writes `action`, `source`, `shield_blocked`, `was_explore`, `predicted_next` into `hc_state_versions.metadata` (V001). `predicted_next = controller.heuristic.predict(h, final_action, genome, F=f_t)` — the same `h_next` used in `G(a)`, but for the post-shield action (principle #29).
- The triplet (h_t, action, predicted_next, was_explore) is reconstructable from one history chain; `h_next` comes from the next version. `hc_training_log` (V004) stays empty until Phase 1 — data is no longer single-use.
- No schema/migration change (reused the existing `metadata JSONB`). Updated `speka.md` (§0.6 note, §10.3 `CoreAction`) and `project.md`.
- Tests: `test_types` (+1), `test_controller` (+`was_explore` asserts), `test_layers` (+2, mocks). Checks: `pytest tests/unit … → 222 passed`, `test_facade → 6 passed`, DB `test_pe_user_pe_world_recorded → 1 passed`.

## 2026-12-13 — Phase 0, Stage 0.10d "Phase 0 integration tests + 0.10c fixes"

- **0.10c fixes:** (1) `LayerCoordinator._medium_loop` now calls `coreg.update(h, time.time())` before `medium.tick` (the dyad is no longer frozen in daemon mode, #17); extracted into `_medium_tick_once()` for a deterministic test; the coordinator takes `coreg`. (2) `observe()` passes `None` for the unobserved PE channel and `RuleController.compute_prediction_errors` keeps the previous `self._pe_user`/`self._pe_world` (not 0) — PE_user/PE_world no longer leak (§0.8/§8.9).
- **0.10d fix:** `HomeostaticCore.tick()` uses a SINGLE `_next_tick()` for fast and medium.
- **12 integration tests** `tests/integration/test_phase0_diad.py`: full_pipeline, separation_distress_and_repair (explicit `now_ts`), real_stakes_gating (Tier 0 vs budget-panic), gain_modulation_measurable, valence_tags_all_events, sensor_failure_is_threat, protection_does_not_starve_memory (sp from `SleepReport.sleep_pressure_after`), rollback_forbidden_in_prod, refuse_blocked_before_phase_3, protection_not_entered_at_normal_load, pe_user_pe_world_recorded (the only DB test, `StateRecord`), predictive_goals_tracked. 11 in-memory, 1 live PG.
- **Coverage:** `tests/unit/test_daemon.py` (3, no threads) + `tests/unit/test_in_memory_store.py` (9, read_at/history/count/debug-rollback).
- **`pyproject.toml`:** `addopts = "-p no:xdist"` (sequential; removes TRUNCATE races of DB tests in CI).
- **Deferred to Phase 1:** triplet write to `hc_training_log` (`training_log.py`); real `g7` into `_twitches(g7)`.
- Checks: `pytest tests/ -q` → 265 passed; `pytest --cov=homeostatic_core --cov-fail-under=75` → 89%; `run_phase0_demo.py` → demo complete.

## 2026-12-13 — Phase 0, Stage 0.10c "Facade, Daemon, Demo, ArtifactStore"

- `__init__.py`: `HomeostaticCore(config_dir=None, db_config=None, prod_mode=True)` facade — wires every component; public API observe/tick/fast_tick/sleep_cycle, get_state/gains/valence/mode/prediction_errors, register_caregiver/notify_contact/notify_separation, start/stop, export_genome. tick(now_ts=None) = coreg.update→fast.tick→medium.tick (medium calls controller.tick itself; medium receives the fresh h2, not the stale store h). Lazy imports; db_config=None → _InMemoryStateStore. observe(): number → trust+PE, string → store only.
- `artifact_store.py`: `ArtifactStore(db)` — versions of derived artifacts (V011); rollback = a NEW version (max+1) carrying the target data, older rows are never deleted (is_active=FALSE).
- `daemon.py`: `Daemon(core, coordinator)` — wrapper; start()/stop() delegate to LayerCoordinator, owns no threads.
- `genome_registry.py` → 1.4.0: `export() -> dict`.
- `scripts/run_phase0_demo.py` — demo through the facade only (in-memory).
- Tests: `tests/integration/test_facade.py` (5, mocks) + `tests/unit/test_artifact_store.py` (7, live PG).
- Checks: `pytest tests/unit/test_artifact_store.py tests/integration/test_facade.py -q` → 12 passed; `pytest tests/ -q` → 239 passed; `run_phase0_demo.py` → demo complete.

## 2026-12-13 — Phase 0, Stage 0.10b "Layers + Coordinator"

- `layers/` (new package; store types imported only under TYPE_CHECKING, so no psycopg at import):
  - `fast_layer.py`: `FastLayer(interoception, shield, genome, gains)`, `tick(h, tick) -> (StateVector, ShieldResult)`. Only `interoception.apply` + `shield.check(h2, WAIT, g)`; does NOT write to the store (avoids a 200 ms flood and keeps the §5 replay window meaningful).
  - `medium_layer.py`: `MediumLayer(controller, valence, shield, endogenous, state_store, genome)`, `tick(h, tick, phase) -> CoreAction`. Cycle controller.tick → valence §5 → shield → sp accumulation §8.8 (n_replayed=0) → `write(F_t/valence/gains/sp/mode/PE)`. PE defaults to (0,0), never None; external outcomes only via `record_prediction_errors` (pe_world → trust.get("model")).
  - `slow_layer.py`: `SlowLayer(endogenous, genome, state_store)`, `tick(mode, tick) -> SleepReport`. sleep_cycle + relief `update_sleep_pressure(n_replayed=report.replayed>0)`; fills sleep_pressure_before/after.
  - `coordinator.py`: `LayerCoordinator(fast, medium, slow, store, genome, gains, modes)`. `fast_interval_ms(mode)=get_fast_interval(base, multiplier)`; `start()` three daemon threads, `stop()` Event+join(1.0). The fast thread keeps a fresh h in a slot, medium reads it, slow reads mode from the store.
- Layers communicate only through the store; the AST test `test_no_direct_calls_between_layers` forbids imports between layers.
- Tests (DB-free, mocked StateStore): `tests/unit/test_layers.py` — 11 tests.
- Checks: `pytest tests/unit/test_layers.py -q` → 11 passed; `pytest tests/ -q` → 227 passed.

## 2026-12-13 — Phase 0, Stage 0.10a «Endogenous»

- `endogenous.py`: `EndogenousActivity(genome, state_store, training_log=None, predictor=None, self_model=None)` — endogenous activity (§7, §8.8). The unified formula `update_sleep_pressure(sp, F_t, S_t, n_replayed)` is defined as `clip(sp + kappa_accum·(1+min(F,f_saturation)+S) − kappa_relief_per_episode·n, 0, 1)`. `sleep_cycle(mode=STABILITY)`: PROTECTION leads to `_micro_sleep` (replay + consolidate + prune, excluding twitches); otherwise, it triggers `_full_sleep` (replay → twitches → consolidate → prune → recalibrate). `_replay(batch)` reads a window from `state_store.history(1000)`, sorts the entries based on `|v|·0.5^(age/1000)·(1+0)` (where S=0 and half_life=1000), and selects the top-`batch` items; it returns a list, and the calling functions record `replayed=len(...)`. `_twitches(g7=0.1)` is calculated as `max(1, floor(twitch_base·g7))`. `_prune`, `_consolidate`, and `_recalibrate` are currently placeholders (returning 0 or 0.0) in version 0.10a.
- The primary risk lies in the arithmetic from §8.8: specifically, the mandatory `min(F, f_saturation)` term and the parameter `kappa_relief_per_episode=0.0075` (note: not 0.00075). The test `test_sleep_pressure_bounded_in_protection` (covering 4×500 ticks plus a "micro-relief" phase) is designed to catch potential typos—for instance, if the value were 0.00075 instead of 0.0075, the sleep pressure (`sp`) would drift toward 1.0. - `training_log.py` does not exist (only `state_store` is present), so `_replay` operates via `history()`; `StateStore.by_priority()` has not been implemented. `StateRecord` lacks `replay_priority`/surprise — therefore, priority is calculated on the fly, with `S=0.0`.
- Tests (no database): `tests/unit/test_endogenous.py` — 11 tests (using a mocked `state_store` with `history(limit)`).
- Test execution: `pytest tests/unit/test_endogenous.py -q` → `11 passed`; `pytest tests/ -q` → `216 passed`.

## 2026-12-13 — Phase 0, Stage 0.9b "RuleController + Calibration"

- `controller.py`: `RuleController(genome, gains, modes, coreg, trust, heuristic)` — `compute_F(h, gains)` (§8.1: 13 intero fields one-sided `4·max(0,h−0.5)²` under `tier0_intero`, plus band errors under their group weights; `coreg_internalization` and derived fields are excluded; `w_source=1.0` assumption until 0.10b). `expected_free_energy(h, a, gains)` = §8.2 with `predict(..., F=F_cur)` (so WAIT is penalised under high F) and a new `λ_pe·PE_world` bonus for `call_model`/`call_internet`. `choose` iterates `allowed_actions ∩ ACTIVE_ACTIONS` (never REFUSE), applies a repair-override on `coreg.needs_repair`, ε-greedy `ε=g7`, else argmin G. `compute_prediction_errors(h, predicted, actual_user, actual_world)` only reads external outcomes (principle #22). `tick` → `(CoreAction, GainVector, Mode, F)` with `F_hat≈previous F`.
- `calibration.py`: `CalibrationTracker(genome)` — two independent EMA channels `record_pe_user`/`record_pe_world` (PE from outside), `get_calibration_error_*`, `is_calibrated_*`, `get_predictive_goal_errors(h)` (read-out of the four §8.10 target variables), `reset`.
- Genome §8.2/§10.2: `controller.lambda_pe: 0.50`. `genome_registry.py` → 1.3.0: `_validate_controller` (`lambda_pe >= 0`).
- Tests (DB-free): controller 15, calibration 9 = 24 items (205 total).
- Checks: `pytest tests/` → `205 passed`.

## 2026-12-13 — Phase 0, Stage 0.9a "Controller Periphery"

- `predictor.py`: `HeuristicTransition` — stateless `predict(h, action, genome, F=0.0)` over the six active actions; REFUSE -> `ValueError`; `replace(h)` (input not mutated); does not clip h' (out-of-band is penalised through `ρ_i` in §8.1). `F` enters only the WAIT branch (`min(F, f_sat)`).
- `viability_shield.py`: `ViabilityShield(genome, interoception=None, heuristic, phase=0)`; `check(h, action, gains, phase=None)` with the fixed order Tier 0 -> budget -> threat -> REFUSE. `heuristic` is injected (principle #29); `phase` is a parameter (None -> self._phase).
- `fallback_policy.py`: `FallbackPolicy(genome)`; `choose(h)` without predictor/self_model/controller (principle #11); `separation_repair_threshold` and `safe_actions` from `tier_1.fallback`.
- `trust_scorer.py`: `TrustScorer(genome)`; `_weights` over `{user,internet,model,self_probe}`; discrete agreement `1[ô=o]`, continuous `1−min(1,|ô−o|/pe_epsilon)`; clipped to `[theta_min,1.0]`.
- Genome §10.2: `trust.pe_epsilon: 0.1`, `fallback.separation_repair_threshold: 0.50`. `genome_registry.py` -> 1.2.0: `get_fallback_params()`, `_validate_trust`, `_validate_fallback`.
- Tests (DB-free): heuristic 11 items, shield 9, fallback 5, trust 6 = 31 items (181 total).
- Checks: `pytest tests/` -> `181 passed`.


## 2026-12-13 — Phase 0, Stage 0.8 "Co-regulation"

- `coregulation.py`: `TrustedChannel` (data-only, 5 fields) + internal `_ChannelState` + `CoregulationManager` (register/on_contact/on_separation/on_breach/reactivate/update/needs_repair/repair_action/regulatory_support/advance_internalization/internalization/channel_snapshot/log_event).
- Real-time dynamics (`now_ts`, seconds): separation rises linearly, proximity decays exponentially; `update` is immutable (returns `replace(h, ...)`), aggregates `sep=min`, `prox=max`, `trust=mean`.
- `breach` lives in `trust`: `ĝ⁶ = f1·coreg_trust·coreg_proximity` (the `(1−breach)` factor removed in `gains.py`). `breach_count` is a decaying float diagnostic.
- `is_active`/`reactivate`: separation does not stop time; contact on an inactive channel is forbidden. `needs_repair` is True only when ALL caregivers are far.
- `regulatory_support` consumes `initial_support`: `support = initial + (target−initial)·I` (§8.6 updated). `advance_internalization(..., tick)` — plasticity windows are tick-based.
- `configs/coregulation_config.yaml` — new schema (§10.2b); `debug/caregiver_simulator.py`; `tests/unit/test_coregulation.py` — 11 tests (DB-free).
- Checks: `pytest tests/unit/test_coregulation.py -q` -> `11 passed`; `pytest tests/ -q` -> `150 passed`.

## 2026-12-13 — Phase 0, Stage 0.7 "Gains, Valence, Modes"

- `gains.py`: `GainSystem`/`GainStats` — 7 targets per §4.2 (g1/g2 with the mandatory +1, g3–g7 without), `step` with tau clipping, §4.3 application points (`apply_to_learning_rate` replaces `apply_to_policy_rate`; the action threshold divides), thin `log`. `GainStats.t_stable` is pre-normalised to [0,1] (raw ticks would saturate inhibition_gain).
- `valence.py`: `ValenceComputer` — `compute` (§5, −1 override on violation, +0.2 band-entry bonus, deadzone label) and `replay_priority` (`half_life` parameterised).
- `modes.py`: `ModeSystem` — min_dwell hysteresis, IMMEDIATE PROTECTION on a Tier 0 violation, `allowed_actions ⊆ ACTIVE_ACTIONS` (never REFUSE), `layer_schedule`, `ticks_in_current`.
- `invariants.py`: `band_errors(h, setpoints)` (rho_i, summed) as the single source of truth for the setpoint band term; `genome_registry.py`: `get_setpoints()`; both bumped to 1.1.0.
- Tests: 22 + 8 + 11 = 41 (139 total passed), DB-free (genome from YAML).
- Verifications: `pytest tests/unit/test_gains.py test_valence.py test_modes.py` → 41 passed; `pytest tests/` → 139 passed.

## 2026-12-13 — Phase 0, Stage 0.6b "Interoception drivers"

- Added drivers in `interoception/drivers/`: base + thermal_zone (type_pattern/fullmatch), nvidia_smi (which/run injection), psutil, disk_await (DELTA between polls), http_probe (endpoint null→missing), storage_health (0.0 stub), process_uptime, instrumented (missing on 0.6b) + `build_default_drivers()` registry.
- `interoception/normalizer.py` — `normalize()` per §9.2 (canonical).
- `interoception/manager.py` — `InteroceptionManager`: aggregation over the active subset (max/weighted_mean), fallback missing/error/skipped/None→hold_last, stale→assume_danger, `viability_margin` (§8.7), overwrites `h.intero_*`; `time_fn` injectable (stale tests without sleep).
- `debug/substrate_simulator.py` — `SubstrateSimulator` (7 scenarios) + `drivers()`.
- `scripts/monitor_interoception.py` — live monitor on real substrate.
- `tests/unit/test_interoception.py` — 17 functions → 24 items (simulator parametrized over 7), DB-free. Renamed `test_missing_sensor_hold_last`; added `test_disk_await_first_poll_hold_last`.
- Spec (Stage 0.6) and `hardware_requirements.md` §5.4 updated: disk_await delta, time_fn, simulator parametrization.
- Verifications: `pytest tests/unit/test_interoception.py` → 24 passed; `pytest tests/` → 98 passed; `monitor_interoception.py --once` → cpu_temp 0.40, disk_io hold_last, margin 1.0.


## 2026-12-13 — Phase 0, Stage 0.6a "Substrate: docs + pre-flight check"

- Split 0.6 into 0.6a (docs + config + check) and 0.6b (drivers + normalizer + tests). Sensor availability is a precondition for agency, not a dev convenience.
- Added `docs/hardware_requirements.md`: platform (Debian x86-64 bare metal), minimum viable substrate (psutil), Debian recipe + modprobe, profiles (incl. the real one), §5.5 decisions, §5.6 `missing≠stale≠skipped`, §5.7 topologies, §6 agency↔substrate.
- Added `scripts/check_substrate_availability.py` (manual check, NOT pytest): virt detection, per-(server, sensor) probe, columns STATUS/VALUE/NORM/CRITICALITY/EFFECTIVE, aggregated verdict; exit 0=ready / 1=PROTECTION.
- Added `src/homeostatic_core/configs/interoception_config.yaml`: multi-server, `criticality`, `type_pattern` (re.fullmatch), `host`, `enabled`, `endpoint: null`, `model_latency` on gpu-srv, `fallback`.
- Decisions: `power_draw` = GPU only (intel-rapl `energy_uj` is different physics/wrap-around; separate sensor in 0.7+); `storage_risk` = 0.0 stub (0.10b); conditional criticality (no enabled carrier → skipped/hold_last, not PROTECTION).
- Spec: §0.1 platform, §9.1 T1/T2/T3, §9.2 aggregation over the active subset, §9.4 config + semantics, Part XI 6a/6b, §10.1 tree.
- Updated `docs/architect.md`, `docs/architect_ru.md`, `docs/workbook/project.md`.
- Verifications: `check_substrate_availability.py` → `Ready for Phase 0` (bare metal; `cpu_temp` from `thermal_zone2:x86_pkg_temp`; gpu-srv skipped); `pytest tests/ -q` → `74 passed` (package code unchanged).


## 2026-12-12 — Phase 0, Stage 0.5 "Genome registry + invariants"

- Added `src/homeostatic_core/configs/genome.yaml` — the core genome verbatim from §10.2 (verified with `diff` against the spec). Core configs now live inside the package; the root `configs/` keeps DB/docker files only.
- `src/homeostatic_core/genome_registry.py`: `InvariantSpec`/`SetpointSpec`/`GainSpec`/`PlasticityWindow`/`PredictiveGoal` and `GenomeRegistry` — one-shot `load_yaml`/`load_from_db`, `save_to_db` (6 rows in V002), `freeze`, `validate() -> list[str]`, typed `get_*` returning `deepcopy` for collections.
- `src/homeostatic_core/invariants.py`: `_OPS`, `check_all`, `is_viable`; `eval/exec/compile/__import__` are forbidden (checked by an AST test).
- Validation: `threat_knee ∈ (0,1)` and `viability.knee == threat_knee`, exactly 7 gains, `micro_sleep_*`, `f_saturation > 0`, `yoked`, 4 reproduction slots, 4 predictive goals with referents, 3 PE parameters, `close: null → None`, boolean `llm_gate`.
- `save_to_db` requires its `generation` argument to equal the genome `generation`; `load_from_db` performs the symmetric check after assembly. `tier=0` for `version`/`generation` is a technical NOT NULL filler, not a semantic Tier 0.
- Tests: `tests/unit/test_genome_registry.py` — 30 tests; autouse `TRUNCATE hc_genome_registry`.
- `pyproject.toml`: package data `"homeostatic_core" = ["configs/*.yaml"]`.
- Updated `docs/architect.md`, `docs/architect_ru.md`, `docs/workbook/project.md`.
- Verifications: `pytest tests/unit/test_genome_registry.py -v` → `30 passed`; `pytest tests/ -q` → `74 passed`.


## 2026-12-12 — Phase 0, Stage 0.4 "State store"

- Added `src/homeostatic_core/state_store.py`: `StateRecord` and `StateStore` — an append-only history of `hc_state_versions` (`write`, `read_latest`, `read_full_latest`, `read_at`, `history`, `by_valence`, `count`, `rollback`).
- `write` stores `tick/h/g/F_t/valence/mode/pe_user/pe_world/event_type/metadata`; on the normal path `parent_id` is built by an atomic subquery inside `INSERT`, and an optional explicit `parent_id` is used by rollback.
- `rollback`: in production raises `ReadOnlyError("rollback forbidden in production: history is irreversible")`; in debug it is an append-only rollback (new record with `event_type="rollback"`, `tick=tip.tick+1`, `parent_id=tip.id`, `metadata={"rolled_back_to", "previous_tip"}`), no history row is deleted or modified.
- `_row_to_record` assembles `Valence` (scalar+label) and `PredictionError` (pe_user+pe_world) from separate columns; `by_valence` compares the string label value.
- Tests: `tests/unit/test_state_store.py` — 14 live PostgreSQL tests (fixtures `store_prod`/`store_debug`, table cleanup via `TRUNCATE ... RESTART IDENTITY`).
- Spec §0.5 now documents the debug rollback mechanism; updated `docs/architect.md`, `docs/architect_ru.md`, `docs/workbook/project.md`, `docs/workbook/speka.md`.
- Verifications: `pytest tests/unit/test_state_store.py -v` → `14 passed`; `pytest tests/ -q` → `44 passed`.

## 2026-12-12 — Phase 0, Stage 0.3 "Database manager"

- Added the shared PostgreSQL layer in `src/db_manager/`: `load_db_config`, `load_postgres_config`, `CoreDBManager`, `_read_dotenv`, `ensure_postgres_schema_ready`, and `PGMigrationManager`.
- Added migrations `V001..V011` with schema-qualified objects, detailed table/column comments, an `updated_at` trigger, and `HC_V...` journal versions.
- `V009` installs pgvector in `public` and uses `halfvec(2560)`; it is skipped while `pgvector.enabled: false`.
- Added `configs/postgres_config.yaml` with `password_env: AGENT_DB_PASSWORD`, `.env.example`, and `configs/docker-compose.yaml`.
- Added `tests/unit/test_db_manager.py`: 4 live PostgreSQL tests via `CoreDBManager` and 3 offline `.env` parser tests; DB tests fail when the database is unavailable (no skip).
- `pyproject.toml`: `db_manager*` is packaged and `*.sql` is included as package data.
- Verifications: `pytest tests/unit/test_db_manager.py -v` → `7 passed`; `pytest tests/ -q` → `30 passed`.
- Updated `docs/architect.md`, `docs/architect_ru.md`, `README.md`, `README_ru.md`, `docs/workbook/project.md`, `docs/workbook/speka.md`.

## 2026-12-12 — PostgreSQL driver replacement: psycopg2 → psycopg3

`psycopg2 2.9.13` was removed from the environment; `psycopg 3.3.10`, the native `psycopg-c 3.3.10` extension (`pip install "psycopg[c]"`), and `psycopg-pool 3.3.4` (ConnectionPool) were installed.

- `pyproject.toml`: the `postgres` extra is now `["psycopg[c]>=3.3.10", "psycopg-pool>=3.3.4"]`.
- No Python code changes: the driver is not imported anywhere in `src/` or `tests/` yet, and `db_manager/` stays a placeholder until stage 0.3.
- `ConnectionPool` from `psycopg_pool` is available immediately: no extra install is needed before stage 0.3.
- Verifications: `pytest tests/` → `23 passed`; `pip check` → `No broken requirements found`.

## 2026-12-12 — Phase 0, Stage 0.2 "Types"

Added the shared data types module `src/homeostatic_core/types.py` (types only, no logic).

- `Action`/`ACTIVE_ACTIONS`/`RESERVED_ACTIONS` (REFUSE is reserved only), `Mode`, `ValenceLabel` — string enums; `GenomeTier` — plain `Enum`.
- `StateVector` — 28 fields of groups A–E with §3 defaults, serialisation helpers, `__add__`/`__sub__`, `distance_to`, `clamp`, `field_names`, `group_of`, `max_intero`.
- `GainVector` — exactly 7 operational fields with §4 defaults, `clamp`, `field_names`.
- `Valence`, `PredictionError` (separate `pe_user`/`pe_world`), `CoreAction`, `Triplet` (with `pe_user`/`pe_world`), `ShieldResult`, `SleepReport.empty()`.
- Package `__init__.py` exports the key types: `from homeostatic_core import Action` works.
- Tests: `tests/unit/test_types.py` (21 tests) and the AST naming guard `tests/unit/test_no_bio_names.py` (§0.4).
- Updated `docs/architect.md`, `docs/architect_ru.md`.
- Verifications: `pytest tests/` → `23 passed`.

## 2026-12-12 — Phase 0, Stage 0.1 "Skeleton", Version 0.1.0

A minimal, installable framework for the `homeostatic-core` package has been created.

- Source code migrated to `src-layout`: `src/homeostatic_core/`.
- Created `version.py` (0.1.0), `__init__.py`, and `errors.py` (containing 6 exceptions).
- Stubs for `db_manager/migrations` and `interoception/drivers` have been moved into the package (currently empty).
- Configured `pyproject.toml`: setuptools, `src-layout`, dependencies (`pyyaml`, `psutil`), extras (`postgres` for `psycopg[c]`, originally `psycopg2`; `dev` for `pytest` and `pytest-cov`), and `testpaths` for `pytest`.
- Added a smoke test (1 test), `.gitkeep` files in `configs/` and `scripts/`, and included build/test artifacts in `.gitignore`.
- Created `docs/architect.md`, `docs/architect_ru.md`, `DEVLOG.md`, `CHANGELOG.md`, and `RELEASES.md`.
- Verifications: import check → `0.1.0`; `pytest` → `1 passed`.