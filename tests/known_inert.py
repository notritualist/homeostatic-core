"""
tests/known_inert.py

Registry of Phase-0 genome parameters that ARE consumed by code but have no
runtime effect on the current phase (wiring debt). Triage classes:

  A — дефект проводки (параметр Фазы 0 по спеке, но не применён в рантайме);
  B — пробел сценария (сценарий надо расширить, НЕ маркировать);
  C — слепота метрик (вектор метрик надо расширить, НЕ маркировать);
  D — инертно по арифметике (законный phase_gate).

In this registry live parameters that the mutation test cannot make effective on
Phase 0, each with its triage class:
  A — дефект проводки (параметр по спеке должен работать, но не применён);
  B — пробел сценария (детерминированно разыграть эффект не удалось; нужен
      отдельный сценарий/сглаживание — это НЕ дефект проводки).

Class C ("слепота метрик") entries are NOT kept here: they were resolved by
extending the metric vector (e.g. band_entry_bonus, pe_epsilon). Class D
(b2, max_candidates) is handled through ``tier_1.phase_gate`` instead.

"""

__version__ = "1.0.0"
__description__ = "Known Phase-0 inert parameters (class A wiring debt) with triage notes"

# путь к листу генома -> (класс, краткое обоснование на английском для pytest.reason)
KNOWN_INERT: dict[str, tuple[str, str]] = {
    # g2/g3/g4 gain coefficients (triaged by axis):
    #   b1/b2/b3 (g2 action_precision) — class D: consumers are θ_act (Phase 2) and
    #       η_policy (Phase 1), so they are phase-gated in genome.yaml (phase_gate=1);
    #   c1/S_ref (g3 arousal_gain) — WIRED but DORMANT: arousal>0.7 now doubles the
    #       observational learning rate in the facade (Phase 0), but g3 stays ≤0.6 in
    #       the deterministic scenarios, so the doubling never fires (class B below);
    #   d1/d2 (g4 inhibition_gain) — FIXED: dwell = max(min_dwell_ticks, 1+⌊10·g4⌋)
    #       drives hysteresis, and the chronic-drive counter (§6) guarantees a
    #       chronically violated variable still opens EXPLORATION — so g4 is applied
    #       AND convergence holds (sigma_user reduces, F→0). Not inert any more.
    # pe_calibration_window is read into CalibrationTracker._window but never used.
    "tier_1.prediction_error.pe_calibration_window": (
        "A",
        "CalibrationTracker._window is assigned but never read (dead field)",
    ),
    # Initial 'internet' trust weight is updated in observe but never read back:
    # F uses the 'model' channel for sigma_world and PE_world uses trust.get('model').
    "tier_1.trust.initial_internet": (
        "A",
        "the 'internet' trust weight is updated but never read back (F/PE use 'model')",
    ),
    # FallbackPolicy (which consumes separation_repair_threshold) is not wired into the
    # HomeostaticCore facade; the controller's repair override uses coreg.needs_repair.
    "tier_1.fallback.separation_repair_threshold": (
        "A",
        "FallbackPolicy is not wired into the live facade (repair uses coreg.needs_repair)",
    ),
    # The user calibration channel (get_calibration_error_user) is computed but NOT
    # consumed by the loop: only get_calibration_error_world feeds pending_kappa.
    # So pe_user_smoothing only shapes a read-out EMA, not behaviour.
    "tier_1.prediction_error.pe_user_smoothing": (
        "A",
        "user calibration channel is not consumed by the loop (only world feeds kappa)",
    ),
    # NOTE: sigma_self/sigma_world {initial,target}_support are no longer inert.
    # HeuristicTransition.predict now scales SELF_PROBE/SAFE_PROBE (sigma_self) and
    # CALL_MODEL/CALL_INTERNET (sigma_world) by CoregulationManager.regulatory_support,
    # symmetrically to QUERY_USER (sigma_user). They were removed from this registry.
    # --- Class B: scenario gap (NOT a wiring defect) — deterministic exercise
    #     is fragile: the query_user affiliation bonus is masked by repair override /
    #     tiebreaker; and sp_delta at the 500-tick interval lands far from the
    #     force_delta window. Needs a dedicated scenario in a follow-up.
    "tier_1.controller.lambda_affiliation": (
        "B",
        "scenario gap: query_user bonus masked by repair-override/tiebreaker; needs a "
        "controlled near-tie scenario to observe the -lambda_a*g6*sep term",
    ),
    "tier_1.endogenous.micro_sleep_force_delta": (
        "B",
        "scenario gap: sp_delta at the 500-tick interval sits far from the "
        "force_delta window; needs a scenario with slow, steady sp accumulation",
    ),
    # g3 arousal-doubling is wired (§4.3, facade observational arc). Now that g4
    # drives dwell, g3 also feeds ĝ⁴ (→ dwell), so c1 became alive via g3→g4→dwell
    # and was removed from this registry. S_ref still does not cross a dwell-integer
    # boundary in the deterministic scenarios → class B (sustained high-surprise run).
    "tier_1.gain_coefficients.arousal_gain.S_ref": (
        "B",
        "scenario gap: S_ref's effect on ĝ⁴→dwell stays below the dwell-integer "
        "boundary; needs a sustained high-surprise scenario",
    ),
}

__all__ = ["KNOWN_INERT"]
