"""Pool the weekly replays of H-MM_XAU_DUKASCOPY and apply its pre-registered rejection criteria.

Reads every research/experiments/xau_mt5_<latency>ms_<Saturday>.json written by
``scripts/run_xau_ecn.py --mt5 DIR --week-from ...``, sums PnL, commission and fills per latency,
computes the Sharpe of the per-minute PnL of all weeks together (a minute = 60 seconds with at
least one tick, as sampled by the replay), and the net PnL per such second of market time. Criteria (research/hypotheses/H-MM_XAU_DUKASCOPY.yaml):
rejected when, at 0.1 ms, the pooled net PnL <= 0 or the pooled per-minute Sharpe <= 0.

Output: research/experiments/xau_dukascopy_summary.json and a Markdown table on stdout.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
BEST_LATENCY_MS = 0.1


def pool(files: list[Path]) -> dict[str, object]:
    runs = [json.loads(f.read_text(encoding="utf-8")) for f in sorted(files)]
    pnl = np.concatenate([np.asarray(r["pnl_per_minute"], dtype=float) for r in runs])
    sd = float(pnl.std()) if len(pnl) > 2 else 0.0
    sharpe = float(pnl.mean()) / sd if sd > 0 else 0.0
    net = sum(r["metrics"]["net_usd"] for r in runs)
    return {
        "weeks": [r["week_from"] for r in runs],
        "ticks": sum(r["ticks"] for r in runs),
        "net_usd": round(net, 4),
        "commission_usd": round(sum(r["metrics"]["commission_usd"] for r in runs), 4),
        "fills": sum(r["metrics"]["fills"] for r in runs),
        "kills": sum(r["metrics"]["kills"] for r in runs),
        "guard_divergences": sum(r["metrics"]["guard_divergences"] for r in runs),
        "fills_before_latency": sum(r["metrics"]["fills_before_latency"] for r in runs),
        "markout_60s_usd_by_week": [r["metrics"].get("markout_60s_usd") for r in runs],
        "net_usd_by_week": [r["metrics"]["net_usd"] for r in runs],
        "sharpe_per_minute": round(sharpe, 4),
        "sharpe_annualised": round(sharpe * math.sqrt(525_600), 2),
        "net_usd_per_market_second": net / (len(pnl) * 60) if len(pnl) else 0.0,
    }


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--dir", type=Path, default=ROOT / "research/experiments")
    p.add_argument("--weeks", type=int, required=True, help="number of weeks the plan replays")
    a = p.parse_args()
    out: dict[str, object] = {"hypothesis": "H-MM_XAU_DUKASCOPY", "latencies": {}}
    for lat in ("0.1", "50"):
        files = list(a.dir.glob(f"xau_mt5_{lat}ms_*.json"))
        if len(files) != a.weeks:
            print(f"latency {lat} ms: {len(files)} weeks found, {a.weeks} planned")
            return 1
        out["latencies"][lat] = pool(files)
    best = out["latencies"][f"{BEST_LATENCY_MS:g}"]
    rejected = best["net_usd"] <= 0 or best["sharpe_per_minute"] <= 0
    out["verdict"] = "REJECTED" if rejected else "NOT_REJECTED_NEEDS_FORWARD_TEST"
    (a.dir / "xau_dukascopy_summary.json").write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
    print("| latency | net USD | commission | fills | kills | Sharpe/min | USD per market s |")
    print("|---|---|---|---|---|---|---|")
    for lat, r in out["latencies"].items():
        print(
            f"| {lat} ms | {r['net_usd']} | {r['commission_usd']} | {r['fills']} | {r['kills']} "
            f"| {r['sharpe_per_minute']} | {r['net_usd_per_market_second']:.2e} |"
        )
    print(f"\nverdict: {out['verdict']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
