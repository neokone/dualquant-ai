"""Reserve the H-MM_AS_OFI (or H-MM_SPOT_MEXC) trials before the backtest runs in its own venv.

The plan digest covers the grid, the split, the fee scenarios and the verified input files.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "research/hft"))

from mm_plan import FUTURES_DEV, FUTURES_TEST, GRID, LEAD_GRID, LEAD_HALF_LIFE_S, MAKER_SCENARIOS  # noqa: E402

from dualquant.data.tardis import verify_manifest  # noqa: E402
from dualquant.research.registry import TrialRegistry, load_hypotheses  # noqa: E402


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument(
        "--hypothesis", choices=("H-MM_AS_OFI", "H-MM_SPOT_MEXC", "H-MM_LEADLAG_OKX"), default="H-MM_AS_OFI"
    )
    p.add_argument("--inputs", nargs="*", default=[], help="spot: recorded files to pin")
    p.add_argument("--assets", type=int, default=1)
    a = p.parse_args()
    if a.hypothesis == "H-MM_AS_OFI":
        files = verify_manifest(
            ROOT / "research/data_manifests/tardis_mexc_l2.json", ROOT / "data/external/tardis"
        )
        digests = sorted(f.sha256 for f in files)
        split: list[object] = [FUTURES_DEV, FUTURES_TEST]
    else:
        digests = sorted(hashlib.sha256(Path(f).read_bytes()).hexdigest() for f in a.inputs)
        split = [
            "first half of the recording after 10 s",
            "second half",
            {"5": "colo feed: sendTime + 2.5 ms", "400": "feed as recorded on this host"},
        ]
    grid: list[dict[str, float]] = GRID
    if a.hypothesis == "H-MM_LEADLAG_OKX":
        grid = LEAD_GRID
        split.append({"lead": "OKX bbo-tbt mid, same feed clock", "half_life_s": LEAD_HALF_LIFE_S})
    body = [a.hypothesis, grid, list(MAKER_SCENARIOS), split, a.assets, digests]
    plan = hashlib.sha256(json.dumps(body).encode()).hexdigest()
    registry = TrialRegistry(
        ROOT / "research/experiments/microstructure.jsonl", load_hypotheses(ROOT / "research/hypotheses")
    )
    if plan not in {r.plan_digest for r in registry.reservations()}:
        registry.reserve(a.hypothesis, plan, len(grid) * a.assets, f"GLFT grid x {a.assets} asset(s)")
    print("reserved", plan)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
