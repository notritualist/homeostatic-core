"""
scripts/run_phase0_demo.py

Phase 0 demo driven EXCLUSIVELY through the HomeostaticCore facade (stage 0.10c).

The demo does not build FastLayer/MediumLayer/SlowLayer directly: it constructs
the facade (in-memory store, no database), registers a caregiver, then runs a
few manual medium ticks with numeric observations, a sleep cycle and a genome
export. This is the Phase 0 criterion #4 check ("the script works") and a
smoke-test that the facade wires every component together.

Two usage modes of the core:
  * manual   — call observe()/tick()/fast_tick()/sleep_cycle() directly (this
               demo). Deterministic, no background threads;
  * daemon   — call start()/stop(), which delegate to the layer coordinator's
               fast/medium/slow daemon threads. Do not mix them with manual
               ticks on the same core.

Usage:
    python scripts/run_phase0_demo.py
"""

import logging
import sys
from pathlib import Path

# Запуск без установки пакета: добавляем src в sys.path (editable тоже работает).
SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from homeostatic_core import HomeostaticCore  # noqa: E402  (после правки sys.path)

__version__ = "1.0.0"
__description__ = "Phase 0 end-to-end demo through the HomeostaticCore facade"

# Логгер для модуля
logger = logging.getLogger(__name__)


def main() -> int:
    """Собирает фасад, крутит несколько тиков и печатает состояние."""
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")

    print("homeostatic-core — Phase 0 demo (0.10c facade)")
    print("=" * 68)

    # in-memory, без БД; prod_mode=False — это демонстрация, не боевой контур.
    core = HomeostaticCore(prod_mode=False)
    core.register_caregiver("caregiver-0", 0.85)
    core.notify_contact("caregiver-0")

    print(
        f"store={type(core._state_store).__name__}  "
        f"mode={core.get_mode().value}  "
        f"margin={core.get_state().viability_margin:.3f}"
    )

    for step in range(5):
        now = 1000.0 + step  # UNIX-секунды; детерминированно
        # Чётные шаги — ответ пользователя, нечётные — «мир» (модель).
        if step % 2 == 0:
            core.observe(0.5 + 0.08 * step, "user", "factual")
        else:
            core.observe(0.4 - 0.05 * step, "model", "factual")

        action = core.tick(now_ts=now)
        state = core.get_state()
        gains = core.get_gains()
        valence = core.get_valence()
        pe = core.get_prediction_errors()
        print(
            f"tick {step:>2}  action={action.action_type.value:<12} "
            f"mode={core.get_mode().value:<11} "
            f"valence={valence.scalar:+.3f}({valence.label.value})  "
            f"threat={gains.threat_gain:.3f}  sp={state.sleep_pressure:.4f}  "
            f"pe=({pe.pe_user:.3f},{pe.pe_world:.3f})"
        )

    report = core.sleep_cycle()
    print(
        f"sleep  mode={report.mode.value} replayed={report.replayed} "
        f"twitches={report.twitches} "
        f"sp {report.sleep_pressure_before:.4f}->{report.sleep_pressure_after:.4f}"
    )

    genome = core.export_genome()
    print(
        f"genome version={genome['version']} generation={genome['generation']} "
        f"sections={sorted(genome.keys())}"
    )

    print("=" * 68)
    print("demo complete")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
