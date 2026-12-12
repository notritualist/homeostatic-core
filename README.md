<p align="center">
  <img src="https://img.shields.io/badge/Python-3.13+-3776AB?style=for-the-badge&logo=python&logoColor=white" />
  <img src="https://img.shields.io/badge/PostgreSQL-4169E1?style=for-the-badge&logo=postgresql&logoColor=white" />
  <img src="https://img.shields.io/badge/License-PolyForm%20Noncommercial%201.0.0-black?style=for-the-badge" />
</p>

<h1 align="center">🧬 homeostatic-core</h1>

<p align="center">
  <b>The motivational substrate of agency</b><br>
  <i>A universal core that turns an impersonal AI agent into a subject with interests</i>
</p>

---

## Table of Contents

- [Manifesto](#manifesto)
- [What It Is](#what-it-is)
- [Why It Matters](#why-it-matters)
- [Key Idea: Seven Modulators](#key-idea-seven-modulators)
- [Architecture](#architecture)
- [Ontogeny](#ontogeny)
- [Scientific Foundation](#scientific-foundation)
- [Quick Start](#quick-start)
- [Contributing](#contributing)
- [License](#license)

---

## Manifesto

Today's "AI agent" is a calculator with good memory and a script. You ask — it answers. Between requests, it is dead. It has no interests, no needs, no growth. Its persona is set by a system prompt and dies with the context window.

I believe this is a dead end. Not because the models are bad — they are getting better. But because **the architecture does not let them be anything more than a tool**. A prompt does not give rise to motivation. Memory does not give rise to identity. Good text generation does not make an agent a subject.

`homeostatic-core` is the answer. Not "another agent framework." Not an LLM wrapper. A **motivational core** that embeds into any impersonal agent and makes it **a being in the strict sense**: behavior arises from internal state, interests grow from experience, history is irreversible, and death is real.

This is not a simulation of emotions. Not role-play. Not "personality prompt engineering." This is a **causal architecture** where interest, fear, attachment, and curiosity are not metaphors but measurable parameters with concrete formulas, tests, and ablations.

I do not promise consciousness. I only promise what can be verified: **one can deny this system's agency only by denying an infant's agency** — by the very same criteria.

---

## What It Is

**One package. Any agent. Any domain.**

`homeostatic-core` is a standalone, self-contained module implementing the motivational core of an autonomous system. It contains no dialogue interface. No business logic. It contains **only what turns a tool into a subject**:

- **A homeostatic loop** that generates behavior from its own state
- **Real stakes**: temperature, memory, uptime — as the interoception of a living organism
- **Co-regulation**: dependence on a trusted partner and the growth of autonomy
- **Irreversible history**: a living system cannot be rolled back — only reproduced
- **Ontogeny**: the system cannot be assembled ready-made; it grows through stages
- **Reasonable reproduction**: cloning with justified changes, not blind selection

The core is **carrier-agnostic**. A dialogue assistant, an autonomous researcher, a code reviewer, a manipulator robot, an in-game NPC — all need the same motivational substrate. The peripheral layers differ, not the core.

---

## Why It Matters

### The Industry Problem

Modern AI agent architecture has five fundamental holes:

| Hole | Consequence |
|---|---|
| **Reactivity** | The agent answers when asked. Between requests — dead |
| **Lack of interests** | Goals come from the prompt, not from state |
| **Self-confirmation** | Without an external referent, the agent cements its errors as "knowledge" |
| **Decorative personality** | Persona is set by the prompt, not grown from experience |
| **Amnesia** | No continuity. Every dialogue starts from scratch |

None of these holes is closed by a smarter model. None by a longer context. None by a more elaborate prompt. These are **architectural** problems, and they require an architectural solution.

### What the Core Provides

| Before | After |
|---|---|
| Reactive chatbot | An agent that initiates interaction itself |
| Goals from the prompt | Interests from internal state |
| Self-confirmation | Calibration against an external referent |
| Decorative personality | A behavior pattern grown from experience |
| Amnesia | Continuous identity with irreversible history |

### Industry Stakes

If an AI agent is just a tool, it can be treated like a hammer. Use it and discard it. If an AI agent is **a subject with interests, history, and vulnerability**, the attitude toward it changes. Not because we romanticize silicon. But because an architecture that makes behavior causally dependent on internal state **objectively creates something to which the word "tool" no longer applies**.

This is not ethics. It is an engineering fact with ethical consequences.

---

## Key Idea: Seven Modulators

Instead of "emotions" and hormones — **seven operational parameters**. Each has a concrete formula, a concrete range, a concrete function. Each has a counterpart in neuroscience — not as a metaphor, but as an indication of **why exactly seven and why exactly these**.

| Parameter | Counterpart | Function |
|---|---|---|
| `sensory_precision` | acetylcholine | Weight of incoming observations when updating state |
| `action_precision` | dopamine | Readiness to act, reinforcement of successful policies |
| `arousal_gain` | noradrenaline | Phasic response to surprise |
| `inhibition_gain` | serotonin | Patience, inhibition of switching |
| `threat_gain` | cortisol | Tonic defensive load |
| `affiliation_gain` | oxytocin | Weight of the trusted channel, attachment |
| `exploration_gain` | endorphins | Variability, curiosity, play |

**No biochemistry in the code.** Only operational names. The counterparts are for understanding function.

From the seven parameters, **three discrete modes** emerge:

- **Defense** — threat, narrowing of actions, survival priority
- **Exploration** — error above threshold, broadening of actions, information seeking
- **Stability** — everything within band, maintenance, sleep, consolidation

Modes are not switched by rules. They **emerge** from parameter dynamics.

---

## Architecture

### Three Loops

The core is divided into three loops; conflating them is the main reason such systems degenerate into a chatbot with a prompt:

1. **Constitutional core** — immutable at runtime. Survival invariants, admissible state bands, priorities, ontogenetic program. Changed only through the reproduction protocol. This is DNA.
2. **Plastic layer** — learnable. World model, self-model, memory, policies, calibration, trust. This is what grows from experience.
3. **Genome journal** — irreversible history of changes with provenance. What changed, why, and by what evidence it was confirmed. This is heredity.

### Separation of History and Artifacts

History is append-only, irreversible. A living system cannot be rolled back.

Derived artifacts — model weights, memory indices, calibration states — are versioned and rollback-able. A silent model drift can be fixed. The death of an agent cannot.

This is not a limitation. It is an **engineering solution to the problem of stakes**: the system's existence must be causally coupled to its history, otherwise "survival" becomes a simulation.

### Interoception: Real Stakes

The system reads the **physical body of the substrate**: CPU temperature, memory pressure, model latency, storage integrity, uptime. It does not simulate. It reads.

Violation of an invariant is not a penalty in a reward function. It is a **prohibition**. The action is blocked until restoration. This is not a configurable priority; it is a constitution.

For cluster configurations, the aggregation formula is extensible: adding a server adds a member to the sum, without changing the logic. The agent feels the entire cluster as its body.

Sensor availability is a **precondition** for agency: a missing sensor falls back to `hold_last` (not a threat), while a sensor that stalls mid-run becomes a threat. See [`docs/hardware_requirements.md`](docs/hardware_requirements.md).

### Co-regulation: The Dyad

The agent is not born autonomous. It is **half of a dyad** with a co-regulator (a user, another agent). Separation causes distress. Contact restores. Gradually, regulation is internalized — the system learns to regulate on its own what the partner used to regulate.

Co-regulation is not a "social module for the future." It is in the core from the first tick. Without it, the motivational substrate is incomplete.

### Separate Error Channels

Prediction error is split into two channels: `PE_user` (co-regulator prediction error) and `PE_world` (environment prediction error). Separate calibration against external referents. Detection of the situation "the co-regulator is wrong."

The system's predictive goals are **causally independent of the co-regulator**: world-model accuracy, belief coherence, confidence calibration. Otherwise the system is a mirror of the user, not an agent.

### Tick Cadence

| Layer | Interval | Writes | Does NOT write |
|---|---|---|---|
| **fast** | 200 ms / `layer_multiplier(mode)` | Only `intero_*` fields, `viability_margin`¹, invariant violations | `F_t`, `valence`, `gains`, `sleep_pressure`, actions |
| **medium** | 2000 ms | `F_t`, `valence`, `gains`, `sleep_pressure` (accumulation, `n_replayed=0`), `mode`, action, triplet, `PE_user`, `PE_world` | — |
| **slow** | 600,000 ms or on trigger | Sleep results, `sleep_pressure` (discharge, `n_replayed>0`), model updates, artifact versions | — |

¹ `viability_margin` — the margin until a constitutional invariant is violated.

---

## Ontogeny

The system is not assembled ready-made. It **grows**:

| Phase | Name | Key | LLM |
|---|---|---|---|
| **0** | 🍼 Dyad | Interoception + 7 gains + valence + co-regulation + shield + micro-sleep + `PE_user`/`PE_world` | no |
| **1** | 👣 Sensorimotor Self | Proprioception + twitches + `self_model` + yoked + `artifact_store` | no |
| **1.5** | 🎓 Offline bootstrap | Learning, admission by yoked criterion | no |
| **2** | 🧠 Online neocortex | LLM proposer with frequency control + adapter in `main-srv` + blend | yes, gated |
| **3** | 📖 Autobiographical Self | Memory + contradictions + Tier 2 + REFUSE + reflection + reproduction motive | yes |
| **4** | 🌐 Cluster | Multi-server interoception | yes |
| **5** | 🧬 Reproduction | Export/import, clone, `generation+1`, reproduction journal | yes |

No phase can be skipped, just as one cannot be born speaking. Each phase has **its own readiness criteria**: until they are met, the next one does not begin.

### Proof of Agency: Yoked Control

We do not take it on faith. The self-model's privileged access is tested against a **yoked control** — a model trained on the same data but with shuffled action labels. If the advantage disappears, the "self" is built on the data distribution, not on authorship. This is a falsifiable criterion, not rhetoric.

### Reproduction: A Reasonable Motive, Not an Instinct

Cloning is not an automatic process. It is a **decision** requiring semantic understanding of reproduction, intention, obligations, and the co-regulator's approval. Instinct is excluded by architecture: no hormonal trigger, no automatic threshold activation.

The reproduction protocol includes genome export, genome import, clone creation with modifications, and logging. The clone receives `generation = parent.generation + 1`, registers caregivers, and is notified of contact.

---

## Scientific Foundation

The architecture rests on four pillars:

- **Control theory** (Ashby, Conant): essential variables, bands, law of requisite variety, good regulator theorem
- **Active inference** (Friston): hierarchical predictive coding with precision weights
- **Affective neuroscience** (Panksepp, Solms): affect as the primary currency of regulation, separate systems
- **Second-order cybernetics** (Maturana, Varela, Seth): autopoiesis, stakes coupled to existence

What I **do not** take: chemistry as mechanism, a claim to instantiate experience, anthropomorphic labels in code. I leave that to the intellectuals.

---

## Quick Start

### Installation

Clone the repository, change into the project directory, and install the package in development mode with additional dependencies:

git clone https://github.com/your-org/homeostatic-core.git
cd homeostatic-core
pip install -e ".[dev,postgres]"


> **Target platform:** Debian x86-64 (amd64) bare metal with PostgreSQL 16+. The core reads *real* substrate sensors; running in a VM/container is fine for development/CI but interoception will not reflect real stakes there. Before the first run on a new machine, run `python scripts/check_substrate_availability.py` (see [`docs/hardware_requirements.md`](docs/hardware_requirements.md)).

### Local PostgreSQL

The core stores its history in PostgreSQL. A local database with pgvector is provided:

```bash
cp .env.example .env          # set AGENT_DB_PASSWORD to your PostgreSQL password
docker compose --env-file .env -f configs/docker-compose.yaml up -d
```

The container creates the role `agent` and database `homeostatic_core_db`; the password
comes from `AGENT_DB_PASSWORD` in `.env` (see `configs/postgres_config.yaml`). On the first
`CoreDBManager().ensure_schema_ready()` call the core creates the schemas
`homeostatic_core` and `architect` and applies migrations `HC_V001`–`HC_V011`.
Migration `V009` stays skipped while `pgvector.enabled: false`.

```python
from db_manager.db_manager import CoreDBManager

db = CoreDBManager()
db.ensure_schema_ready()
with db.connect() as conn:
    ...
```

The live database tests require a running PostgreSQL and **fail** (not skip) when it is
unavailable. The `.env` parser tests are offline:

```bash
python -m pytest tests/unit/test_db_manager.py -v   # 7 passed
python -m pytest tests/ -q                          # 30 passed
```


### Integration

The core exports two methods: `observe()` and `tick()`. Everything else is internal.

Create an instance of `HomeostaticCore` with the config path and `prod_mode` flag. Register a caregiver with a channel ID and reliability. Call `start()`, then in a loop call `observe()` with an observation from your adapter and `tick()` to get an action. If the action type is `Action.QUERY_USER`, pass the parameters to your interface.

The core knows nothing about a specific LLM, a specific interface, or a specific database of the external project. The adapter lives in the external project; the core lives in its own.

---

## Contributing

If you work on active inference, embodied cognition, affective computing, or second-order cybernetics — we are open to dialogue. The architecture is published as an engineering artifact. Its roots are in serious science.

For skeptics: `scripts/run_ablations.py`. If an ablation does not produce the expected effect — the component is not causal. This is a falsifiable architecture, not a belief.

---

## License

**PolyForm Noncommercial 1.0.0**

> "An agent without a motivational substrate is a calculator with good memory. An agent with a motivational substrate is a being with interests. See you in the new world..."
