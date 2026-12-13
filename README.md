<p align="center">
  <img src="https://img.shields.io/badge/Python-3.13+-3776AB?style=for-the-badge&logo=python&logoColor=white" />
  <img src="https://img.shields.io/badge/PostgreSQL-4169E1?style=for-the-badge&logo=postgresql&logoColor=white" />
  <img src="https://img.shields.io/badge/License-PolyForm%20Noncommercial%201.0.0-black?style=for-the-badge" />
  <img src="https://img.shields.io/badge/Status-Archived-red?style=for-the-badge" />
</p>

<h1 align="center">🧬 homeostatic-core</h1>

<p align="center">
  <b>Motivational substrate of agency</b><br>
  <i>A universal core that turns an impersonal AI agent into a subject with interests</i>
</p>

> **⚠️ Status: archived project, development closed.**
> The code remains deployable, tests pass, and the instructions below are valid.
> The project was stopped at Phase 0 for architectural reasons — see the
> ["Outcomes: what works, what doesn't"](#outcomes-what-works-what-doesnt) section.

---

## Contents

- [Manifesto](#manifesto)
- [What this is](#what-this-is)
- [Why it is needed](#why-it-is-needed)
- [Key idea: seven modulators](#key-idea-seven-modulators)
- [Architecture](#architecture)
- [Ontogenesis](#ontogenesis)
- [Scientific foundation](#scientific-foundation)
- [Quick start](#quick-start)
- [Outcomes: what works, what doesn't](#outcomes-what-works-what-doesnt)
- [Contributing](#contributing)
- [License](#license)

---

## Manifesto

Today's "AI agent" is a calculator with good memory and a script. You ask it — it answers. Between requests it is dead. It has no interests, no needs, no growth. Its persona is set by a system prompt and dies with the context window.

I believe this is a dead end. Not because the models are bad — they are getting better. But because **the architecture does not let them be anything more than a tool**. A prompt does not give birth to motivation. Memory does not give birth to identity. Good text generation does not make an agent a subject.

`homeostatic-core` is the answer. Not "another agent framework". Not an LLM wrapper. A **motivational core** that embeds into any impersonal agent and makes it **a being in the strict sense**: behavior is generated from internal state, interests grow from experience, history is irreversible, and death is real.

This is not a simulation of emotions. Not role-play. Not "personality prompt engineering". This is a **causal architecture** where interest, fear, attachment, and curiosity are not metaphors but measurable parameters with concrete formulas, tests, and ablations.

I do not promise consciousness. I only promise what can be verified: **you can deny the agency of this system only by denying the agency of an infant** — by the very same criteria.

---

## What this is

**One package. Any agent. Any domain.**

`homeostatic-core` is a separate, self-contained module implementing the motivational core of an autonomous system. It contains no dialogue interface. It contains no business logic. It contains **only what turns a tool into a subject**:

- **A homeostatic loop** that generates behavior from its own state
- **Real stakes**: temperature, memory, uptime — as interoception of a living organism
- **Co-regulation**: dependence on a trusted partner and growth of autonomy
- **Irreversible history**: a living system cannot be rolled back — only reproduced
- **Ontogenesis**: the system cannot be assembled ready-made; it grows through stages
- **Reasonable reproduction**: cloning with justified changes, not blind selection

The core is **agnostic to the carrier**. A dialogue assistant, an autonomous researcher, a code reviewer, a robotic manipulator, an NPC in a game — all need the same motivational substrate. The peripheral layers differ, not the core.

---

## Why it is needed

### The industry problem

Modern AI agent architecture has five fundamental holes:

| Hole | Consequence |
|---|---|
| **Reactivity** | The agent answers when asked. Between requests — dead |
| **Lack of interests** | Goals come from the prompt, not from state |
| **Self-confirmation** | Without an external referent, the agent cements its errors as "knowledge" |
| **Decorative personality** | The persona is set by a prompt, not grown from experience |
| **Amnesia** | No continuity. Every dialogue starts from a clean slate |

None of these holes is closed by a smarter model. None is closed by a longer context. None is closed by a more sophisticated prompt. These are **architectural** problems, and they require an architectural solution.

### What the core provides

| Before | After |
|---|---|
| Reactive chatbot | An agent that initiates interaction itself |
| Goals from the prompt | Interests from internal state |
| Self-confirmation | Calibration against an external referent |
| Decorative personality | A behavior pattern grown from experience |
| Amnesia | Continuous identity with irreversible history |

### Industry stakes

If an AI agent is just a tool, it can be treated like a hammer. Use it and throw it away. If an AI agent is **a subject with interests, history, and vulnerability**, the attitude toward it changes. Not because we romanticize silicon. But because an architecture that makes behavior causally dependent on internal state **objectively creates something to which the word "tool" is inapplicable**.

This is not ethics. It is an engineering fact with ethical consequences.

---

## Key idea: seven modulators

Instead of "emotions" and hormones — **seven operational parameters**. Each is a concrete formula, a concrete range, a concrete function. Each has a counterpart in neuroscience — not as a metaphor, but as an indication of **why exactly seven and why exactly these**.

| Parameter | Counterpart | Function |
|---|---|---|
| `sensory_precision` | acetylcholine | Weight of incoming observations when updating state |
| `action_precision` | dopamine | Readiness to act, reinforcement of successful policies |
| `arousal_gain` | noradrenaline | Phasic reaction to surprise |
| `inhibition_gain` | serotonin | Patience, inhibition of switching |
| `threat_gain` | cortisol | Tonic defensive load |
| `affiliation_gain` | oxytocin | Weight of the trusted channel, attachment |
| `exploration_gain` | endorphins | Variability, curiosity, play |

**No biochemistry in the code.** Only operational names. The counterparts exist to explain function.

From the seven parameters **three discrete modes** emerge:

- **Protection** — threat, narrowing of actions, survival priority
- **Exploration** — error above threshold, expansion of actions, information seeking
- **Stability** — everything in band, maintenance, sleep, consolidation

Modes are not switched by rules. They **arise** from parameter dynamics emergently.

---

## Architecture

### Three circuits

The core is divided into three circuits; conflating them is the main reason such systems degenerate into a chatbot with a prompt:

1. **Constitutional core** — immutable at runtime. Survival invariants, admissible state bands, priorities, the ontogenetic program. Changed only via the reproduction protocol. This is DNA.
2. **Plastic layer** — learnable. World model, self-model, memory, policies, calibration, trust. This is what grows from experience.
3. **Genome journal** — irreversible history of changes with provenance. What changed, why, what evidence confirmed it. This is heredity.

### Separation of history and artifacts

History is append-only, irreversible. A living system cannot be rolled back.

Derived artifacts — model weights, memory indices, calibration states — are versioned and can be rolled back. Silent model drift can be fixed. The agent's death cannot.

This is not a limitation. It is the **engineering solution to the stakes problem**: the system's existence must be causally coupled to its history, otherwise "survival" becomes a simulation.

### Interoception: real stakes

The system reads the **physical body of the substrate**: CPU temperature, memory pressure, model latency, storage integrity, uptime. It does not simulate. It reads.

An invariant violation is not a penalty in a reward function. It is a **prohibition**. The action is blocked until recovery. This is not a configurable priority; it is the constitution.

For cluster configurations the aggregation formula is extensible: adding a server adds a term to the sum without changing the logic. The agent feels the whole cluster as its body.

Sensor availability is a **precondition** of agency: a missing sensor falls into `hold_last` (not a threat), while a sensor that goes silent during operation becomes a threat. See [`docs/hardware_requirements.md`](docs/hardware_requirements.md).

### Co-regulation: the dyad

The agent is not born autonomous. It is **half of a dyad** with a co-regulator (the user, another agent). Separation causes distress. Contact restores it. Gradually regulation is internalized — the system learns to regulate by itself what the partner used to regulate.

Co-regulation is not a "social module for the future". It is in the core from the first tick. Without it the motivational substrate is incomplete.

### Separate error channels

Prediction error is split into two channels: `PE_user` (co-regulator prediction error) and `PE_world` (environment prediction error). Separate calibration against external referents. Detection of the situation "the co-regulator is wrong".

The system's predictive goals are **causally independent of the co-regulator**: world-model accuracy, belief coherence, confidence calibration. Otherwise the system is a mirror of the user, not an agent.

### Tick fixation

| Layer | Interval | What it writes | What it does NOT write |
|---|---|---|---|
| **fast** | 200 ms / `layer_multiplier(mode)` | Only `intero_*` fields, `viability_margin`¹, invariant violations | `F_t`, `valence`, `gains`, `sleep_pressure`, actions |
| **medium** | 2000 ms | `F_t`, `valence`, `gains`, `sleep_pressure` (accumulation, `n_replayed=0`), `mode`, action, triplet, `PE_user`, `PE_world` | — |
| **slow** | 600 000 ms or on trigger | Sleep results, `sleep_pressure` (discharge, `n_replayed>0`), model updates, artifact versions | — |

¹ `viability_margin` — the margin to a constitutional invariant violation.

---

## Ontogenesis

The system is not assembled ready-made. It **grows**:

| Phase | Name | Key | LLM |
|---|---|---|---|
| **0** | 🍼 Dyad | Interoception + 7 gains + valence + co-regulation + shield + micro-sleep + `PE_user`/`PE_world` | no |
| **1** | 👣 Sensorimotor Self | Proprioception + twitches + `self_model` + yoked + `artifact_store` | no |
| **1.5** | 🎓 Offline bootstrap | Training, admission by the yoked criterion | no |
| **2** | 🧠 Online neocortex | LLM proposer with rate control + adapter in `main-srv` + blend | yes, gated |
| **3** | 📖 Autobiographical Self | Memory + contradictions + Tier 2 + REFUSE + reflection + reproduction motive | yes |
| **4** | 🌐 Cluster | Multi-server interoception | yes |
| **5** | 🧬 Reproduction | Export/import, clone, `generation+1`, reproduction journal | yes |

No phase can be skipped, just as one cannot be born already speaking. Each phase has **its own readiness criteria**: until they are met, the next one does not begin.

### Proving agency: the yoked control

We do not take it on faith. The self-model's privileged access is tested against a **yoked control** — a model trained on the same data but with shuffled action labels. If the advantage disappears, the "self" is built on the data distribution, not on authorship. This is a falsifiable criterion, not rhetoric.

### Reproduction: a reasoned motive, not an instinct

Cloning is not an automatic process. It is a **decision** requiring semantic understanding of reproduction, intention, obligations, and co-regulator approval. Instinct is excluded by architecture: there is no hormonal trigger, no automatic activation by threshold.

The reproduction protocol includes genome export, genome import, creation of a clone with modifications, and journaling. The clone receives `generation = parent.generation + 1`, registers co-regulators, and is notified of contact.

---

## Scientific foundation

The architecture rests on four pillars:

- **Control theory** (Ashby, Conant): essential variables, bands, the law of requisite variety, the good regulator theorem
- **Active inference** (Friston): hierarchical predictive coding with precision weights
- **Affective neuroscience** (Panksepp, Solms): affect as the primary currency of regulation, separate systems
- **Second-order cybernetics** (Maturana, Varela, Seth): autopoiesis, stakes coupled to existence

What I do **not** take: chemistry as a mechanism, a claim to instantiate experience, anthropomorphic labels in the code. I leave that to the intellectuals.

---

## Quick start

### Installation

Clone the repository, go to the project directory, and install the package in development mode with extra dependencies:

```bash
git clone https://github.com/your-org/homeostatic-core.git
cd homeostatic-core
pip install -e ".[dev,postgres]"

Target platform: Debian x86-64 (amd64) bare metal with PostgreSQL 16+. The core reads real substrate sensors; running in a VM/container is acceptable for development/CI, but interoception there does not reflect real stakes. Before the first run on a new machine, execute python scripts/check_substrate_availability.py (see docs/hardware_requirements.md).

Local PostgreSQL

The core stores history in PostgreSQL. For local runs there is a container with pgvector:
cp .env.example .env          # set AGENT_DB_PASSWORD equal to the PostgreSQL password
docker compose --env-file .env -f configs/docker-compose.yaml up -d

The container creates the role agent and the database homeostatic_core_db; the password is taken from
AGENT_DB_PASSWORD in .env (see configs/postgres_config.yaml). On the first call,
CoreDBManager().ensure_schema_ready() creates the schemas homeostatic_core and
architect and applies migrations HC_V001–HC_V011. Migration V009 is skipped
while pgvector.enabled: false.
from db_manager.db_manager import CoreDBManager

db = CoreDBManager()
db.ensure_schema_ready()
with db.connect() as conn:
    ...

Live DB tests require a running PostgreSQL and fail (not skip) if it is
unavailable. The .env parser tests run offline:
python -m pytest tests/unit/test_db_manager.py -v   # 7 passed
python -m pytest tests/ -q                          # 377 passed, 5 xfailed

Integration

The core exports two methods: observe() and tick(). Everything else is internal.

Create a HomeostaticCore instance, passing the config path and the prod_mode flag. Register a co-regulator with a channel identifier and reliability. Call start(), then in a loop call observe() with an observation from your adapter and tick() to get an action. If the action is of type Action.QUERY_USER, pass the parameters to your interface.

The core knows nothing about a specific LLM, a specific interface, or a specific external project database. The adapter lives in the external project, the core lives in its own.
Ablations for skeptics
python scripts/run_ablations.py
# A1   PASS ... A10  PASS
# result: 7/7 ablations passed (Phase 0)   (EXIT=0)

If an ablation does not produce the expected effect, the component is not causal. This is a falsifiable architecture, not a belief.
Outcomes: what works, what doesn't

#outcomes-what-works-what-doesnt

The project is closed at Phase 0. An honest report — what remained working and what turned out to be architectural garbage.
What works (and can be used)

Phase 0 ("Dyad") is implemented in full and verified by tests:

    377 green tests, 5 expected failures (xfail), 89% coverage.

    7 Phase 0 ablations (A1/A4/A5/A6/A7/A9/A10) — all PASS. This is an honest causality check: each mechanism is disabled, and the effect really disappears.

    Real interoception: 13 sensors read the physical substrate (CPU/GPU temp, RAM, disk, power, latency, storage). Not a simulation.

    Read-only genome with three tiers (Tier 0/1/2), invariants without eval, ontogenesis.

    Append-only history (hc_state_versions, hc_training_log, etc.) with rollback prohibited in prod. Derived artifacts are versioned and rolled back separately — history ≠ index.

    7 gain parameters, valence, 3 modes with hysteresis, Ashby chronic drive.

    Co-regulation: trusted channel, separation, repair, internalization.

    Separate PE_user / PE_world with separate calibration.

    Sleep homeostat with pressure-based gating (not timer-based), micro-sleep in PROTECTION, full-sleep in STABILITY.

    Efferent arc: actions really reduce sigma_*, convergence to STABILITY proven.

    Parameter mutation guard — finds "parameter is read but has no effect". The best find of the project, portable to any future code.

    Restart continues the loop, not starts over: tick, gains, mode, F_hat, sleep counters, co-regulation, PE channels — everything is restored.

Engineering finds worth porting:

    The AST test test_no_bio_names — prohibition of biological names in code.

    test_genome_params_consumed + test_genome_params_effective — guards against dead parameters.

    The separation "append-only history / versioned artifacts".

    phase_gate in the genome — explicit marking of which parameters are active at which phase.

What turned out to be garbage (and why the project is closed)

1. A core without an environment is a utopia.
The main defect: at Phase 0 h_next = HeuristicTransition.predict(h, a) — the same prediction by which a was chosen. Consequence: ownership_error ≡ 0 by construction, the yoked criterion passes trivially. The whole scientific meaning of the project — proving agency via the yoked control — is untestable on Phase 0 and Phase 1 data. This is not a bug, it is an architectural dead end: you cannot first build causality in a vacuum and then "put" an environment on top of it. The environment is what causality is tested against.

2. ~15 mechanisms were declared, covered by tests, and were not causal.
Nobody wrote kappa/chi; advance_internalization was never called; band_entry was hardcoded to False; avg_delta_plus was always 0 (b1, b2 dead); the sleep homeostat oscillated 0…0.027 at a threshold of 0.55; the efferent arc was open ("Sisyphus"); false STABILITY attractor. All of this was found by review, not by 377 tests. Tests written by the same process as the code check the code's assumptions, not the spec's claims.

3. 11 of 51 genome parameters are inert.
b1/b2/b3 (action_precision) — consumers only in Phase 1/2; S_ref, lambda_affiliation, micro_sleep_force_delta — scenario gap; pe_calibration_window, initial_internet, separation_repair_threshold, pe_user_smoothing, sigma_*.{initial,target}_support — dead wiring. The mutation guard catches this, but catches it after the fact.

4. One concept in four numbers.
Proximity to danger is represented as max_intero(), viability_margin, threat_gain, and mode. Four representations of one thing, each with its own threshold. A validator threat_knee == viability.knee had to be added so that two of them would not drift apart.

5. The three tick layers collapsed.
The slow layer returns an empty SleepReport (sleep moved to medium). Fast does not write to the store, so h is passed in memory — the principle "layers communicate only through state_store" is violated and legitimized as an exception. There are two tick counters (facade + coordinator) — hence the restart bug.

6. Phases 1–5 make no sense on top of this.
Building learnable models on a core where the main metric is identically zero by construction means calibrating them against a tautology. Debugging coefficients there is impossible in principle, not for lack of effort.
The main conclusion

The project proved the opposite of what it intended: an emergent core without an environment is not a path to agency, but a way to build a very complex system in which agency can neither be detected nor refuted. 4 million tokens and two days without sleep — the price of this understanding.

If anyone wants to continue along this line — one should start not with the core but with the environment. One flat loop at 1 Hz, plant separate, 6–7 state numbers, 2 gains, F from 4 terms. If it fits in your head and on one screen — you can grow it. If not — you learn this at 1500 lines, not at 4 million tokens.
Contributing

The project is closed for active development. The code remains open as an engineering artifact and a teaching example of how not to build a motivational core without an environment.

If you work on active inference, embodied cognition, affective computing, or second-order cybernetics and want to build a system in which agency is tested against a real environment from day one — take from this repository what works (see the section above) and avoid what turned out to be garbage.
License

PolyForm Noncommercial 1.0.0

    "An agent without a motivational substrate is a calculator with good memory.
    An agent with a motivational substrate but no environment is a very complex calculator
    that cannot prove it is not a calculator.
    An agent with a motivational substrate and an environment is the subject of the next project."