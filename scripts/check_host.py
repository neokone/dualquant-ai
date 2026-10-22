"""Read-only check of the execution host's low-latency settings (deploy/host/tune_host.sh).

Usage: poetry run python -I scripts/check_host.py [--strict] [--root /]
--strict exits non-zero when any check FAILs or is UNKNOWN (use it on the production host).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dualquant.ops.host_check import Status, check_host  # noqa: E402
from dualquant.risk.clock_guard import read_kernel_clock  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("--root", type=Path, default=Path("/"))
    args = parser.parse_args()
    checks = check_host(args.root)
    width = max(len(c.name) for c in checks)
    for c in checks:
        print(f"{c.status:<8} {c.name:<{width}}  observed: {c.observed}  (expected {c.expected})")
    k = read_kernel_clock(args.root / "sys/class/ptp")
    synced = "synchronised" if k.synchronized else "NOT disciplined"
    print(f"{'INFO':<8} {'kernel clock':<{width}}  {synced}, max error {k.max_error_ns} ns")
    bad = [c for c in checks if c.status is not Status.PASS]
    if args.strict and (bad or not k.synchronized):
        print(f"{len(bad)} check(s) not passing; this host is not tuned for execution", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
