"""
scripts/monitor_interoception.py

Live interoception monitor for Phase 0.6b (real substrate on a Debian machine).

Polls the configured sensors through InteroceptionManager and prints the 13
normalized intero_* values plus viability_margin. This is the "real hardware"
check for Phase 0 criterion #4 ("values change"). Not a pytest test.

Usage:
    python scripts/monitor_interoception.py --once
    python scripts/monitor_interoception.py --interval 1.0
"""

import argparse
import logging
import sys
import time

from homeostatic_core.interoception import INTERO_FIELDS, InteroceptionManager
from homeostatic_core.interoception.manager import DEFAULT_CONFIG_PATH

__version__ = "1.0.0"
__description__ = "Live interoception monitor on real substrate"

# Логгер для модуля
logger = logging.getLogger(__name__)


def _print_snapshot(snapshot, tick: int) -> None:
    """Печатает один снимок: margin и 13 полей с нормой и статусом."""
    print(f"tick={tick}  viability_margin={snapshot.margin:.3f}")
    for field in INTERO_FIELDS:
        value = snapshot.values.get(field, 0.0)
        status = snapshot.statuses.get(field, "?")
        print(f"  {field:<24} {value:>6.3f}  {status}")
    print()


def main(argv=None) -> int:
    """Читает конфиг, поллит субстрат и печатает снимки до Ctrl+C (или --once)."""
    parser = argparse.ArgumentParser(
        description="Live interoception monitor on real substrate (Phase 0.6b)."
    )
    parser.add_argument("--config", default=str(DEFAULT_CONFIG_PATH))
    parser.add_argument("--interval", type=float, default=1.0, help="seconds between polls")
    parser.add_argument("--once", action="store_true", help="print one snapshot then exit")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(message)s")

    manager = InteroceptionManager(args.config)
    tick = 0
    try:
        while True:
            _print_snapshot(manager.collect(tick), tick)
            if args.once:
                break
            tick += 1
            time.sleep(args.interval)
    except KeyboardInterrupt:
        print("stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
