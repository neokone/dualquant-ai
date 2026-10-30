"""Replay H-XAU_SWEEP_M5_REPLAY on the Dukascopy MT5 tick export, with its placebo.

Run: python scripts/run_xau_sweep_m5.py <export dir>
"""

from __future__ import annotations

import json
import sys
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from run_xau_sweep_pyramid import summary  # noqa: E402

from dualquant.data.xau_ticks import read_mt5_dir  # noqa: E402
from dualquant.simulation.sweep_pyramid import SweepRule, run_sweeps  # noqa: E402

RULE = SweepRule(add_at_r=(), max_hold_s=75 * 60, bar_s=300, min_stop_spreads=3.0)


def main() -> int:
    ticks, manifest = read_mt5_dir(Path(sys.argv[1]))
    trades = run_sweeps(ticks.t_ns, ticks.bid, ticks.ask, RULE)
    real = summary(trades, RULE)
    for side, label in ((1, "buys"), (-1, "sells")):
        sub = [t for t in trades if t.side == side]
        real[label] = {"trades": len(sub), "total_net_usd_per_oz": sum(t.pnl_per_oz for t in sub)}
    placebo = summary(
        run_sweeps(ticks.t_ns, ticks.bid, ticks.ask, replace(RULE, flip=True)), replace(RULE, flip=True)
    )
    if real["total_net_usd_per_oz"] <= 0:
        verdict = "REJECTED"
    elif (
        real["positive_weeks"] >= 6
        and real["t_stat"] >= 2
        and min(real["buys"]["total_net_usd_per_oz"], real["sells"]["total_net_usd_per_oz"]) >= 0
    ):
        verdict = "PROMISING"
    else:
        verdict = "INSUFFICIENT_EVIDENCE"
    out = {
        "hypothesis": "H-XAU_SWEEP_M5_REPLAY",
        "source": f"MT5 export {manifest['company']} {manifest['symbol']}",
        "ticks": len(ticks),
        "verdict": verdict,
        "rule_result": real,
        "placebo_flipped_side": placebo,
    }
    (ROOT / "research/experiments/xau_sweep_m5.json").write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
