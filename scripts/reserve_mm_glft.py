"""Reserve the H-MM_GLFT trials before research/hft/mm_backtest.py runs (it runs in its own venv).

The plan digest covers the grid, the latencies, the split and the verified input files.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "research/hft"))

from dualquant.data.tardis import verify_manifest  # noqa: E402
from dualquant.research.registry import TrialRegistry, load_hypotheses  # noqa: E402


def main() -> int:
    files = verify_manifest(
        ROOT / "research/data_manifests/tardis_mexc_l2.json", ROOT / "data/external/tardis"
    )
    grid = [[h, s] for h in (1, 2, 5, 10, 20, 50) for s in (0.0, 0.5, 1.0, 2.0)]
    body = ["H-MM_GLFT", grid, [5, 400], ["2026-07-01", "2026-08-01"], ["2026-09-01", "2026-10-01"]]
    body.append(sorted(f.sha256 for f in files))
    plan = hashlib.sha256(json.dumps(body).encode()).hexdigest()
    registry = TrialRegistry(
        ROOT / "research/experiments/microstructure.jsonl", load_hypotheses(ROOT / "research/hypotheses")
    )
    if plan not in {r.plan_digest for r in registry.reservations()}:
        registry.reserve("H-MM_GLFT", plan, len(grid) * 2, "market-making grid x 2 latencies, MEXC BTC_USDT")
    print("reserved", plan)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
