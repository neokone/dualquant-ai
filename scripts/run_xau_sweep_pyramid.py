"""Replay H-XAU_SWEEP_PYRAMID_REPLAY on the Dukascopy MT5 tick export, with its placebo.

Run: python scripts/run_xau_sweep_pyramid.py <export dir>
"""

from __future__ import annotations

import json
import math
import statistics
import sys
from collections import Counter, defaultdict
from dataclasses import asdict, replace
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dualquant.data.xau_ticks import read_mt5_dir  # noqa: E402
from dualquant.simulation.sweep_pyramid import SweepRule, Trade, run_sweeps  # noqa: E402


def summary(trades: list[Trade], rule: SweepRule) -> dict[str, object]:
    pnl = [t.pnl_per_oz for t in trades]
    weeks: dict[str, float] = defaultdict(float)
    for t in trades:
        d = datetime.fromtimestamp(t.entry_ns / 1e9, UTC).isocalendar()
        weeks[f"{d.year}-W{d.week:02d}"] += t.pnl_per_oz
    sd = statistics.stdev(pnl) if len(pnl) > 1 else 0.0
    return {
        "rule": asdict(rule),
        "trades": len(trades),
        "outcomes": dict(Counter(t.outcome for t in trades)),
        "units": dict(Counter(t.units for t in trades)),
        "total_net_usd_per_oz": sum(pnl),
        "mean_net_usd_per_oz": statistics.fmean(pnl) if pnl else 0.0,
        "mean_r_usd": statistics.fmean(t.r_usd for t in trades) if trades else 0.0,
        "mean_net_in_r": statistics.fmean(t.pnl_per_oz / t.r_usd for t in trades if t.r_usd > 0) if trades else 0.0,
        "t_stat": statistics.fmean(pnl) / (sd / math.sqrt(len(pnl))) if sd > 0 else 0.0,
        "weeks": dict(sorted(weeks.items())),
        "positive_weeks": sum(v > 0 for v in weeks.values()),
    }


def main() -> int:
    ticks, manifest = read_mt5_dir(Path(sys.argv[1]))
    rule = SweepRule()
    real = summary(run_sweeps(ticks.t_ns, ticks.bid, ticks.ask, rule), rule)
    flip = replace(rule, flip=True)
    placebo = summary(run_sweeps(ticks.t_ns, ticks.bid, ticks.ask, flip), flip)
    if real["total_net_usd_per_oz"] <= 0:
        verdict = "REJECTED"
    elif real["positive_weeks"] >= 6 and real["t_stat"] >= 2:
        verdict = "PROMISING"
    else:
        verdict = "INSUFFICIENT_EVIDENCE"
    out = {
        "hypothesis": "H-XAU_SWEEP_PYRAMID_REPLAY",
        "source": f"MT5 export {manifest['company']} {manifest['symbol']}",
        "ticks": len(ticks),
        "verdict": verdict,
        "rule_result": real,
        "placebo_flipped_side": placebo,
    }
    (ROOT / "research/experiments/xau_sweep_pyramid.json").write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps({k: v for k, v in out.items()}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
