"""Replay H-XAU_ALLIN_COMPOUND on an MT5 tick export: one attempt per quoted hour, two targets.

Run: python scripts/run_xau_allin_compound.py <export dir>
Output: research/experiments/xau_allin_compound.json and a Markdown table on stdout.
"""

from __future__ import annotations

import json
import statistics
import sys
from dataclasses import asdict, replace
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dualquant.data.xau_ticks import read_mt5_dir  # noqa: E402
from dualquant.simulation.allin_compound import AllInRule, hourly_starts, run_attempt  # noqa: E402

TARGETS = (1.0, 3.0)


def day(t_ns: int) -> str:
    return datetime.fromtimestamp(t_ns / 1e9, UTC).strftime("%Y-%m-%d %H:%M")


def main() -> int:
    ticks, manifest = read_mt5_dir(Path(sys.argv[1]))
    starts = hourly_starts(ticks.t_ns)
    runs = []
    for target in TARGETS:
        rule = replace(AllInRule(), target_usd_per_oz=target)
        att = [run_attempt(ticks.t_ns, ticks.bid, ticks.ask, s, rule) for s in starts]
        goals = [a for a in att if a.outcome == "goal"]
        wiped = [a for a in att if a.outcome == "wiped"]
        runs.append(
            {
                "rule": asdict(rule),
                "attempts": len(att),
                "reached_goal": len(goals),
                "wiped_out": len(wiped),
                "end_of_data": len(att) - len(goals) - len(wiped),
                "goal_rate": len(goals) / len(att),
                "mean_final_equity_usd": statistics.fmean(a.equity_usd for a in att),
                "median_minutes_to_goal": statistics.median((a.end_ns - a.start_ns) / 6e10 for a in goals)
                if goals
                else None,
                "median_minutes_to_wipe": statistics.median((a.end_ns - a.start_ns) / 6e10 for a in wiped)
                if wiped
                else None,
                "median_trades_before_wipe": statistics.median(a.trades for a in wiped) if wiped else None,
                "goal_starts": [day(a.start_ns) for a in goals],
            }
        )
    rejected = all(r["mean_final_equity_usd"] <= AllInRule().deposit_usd for r in runs)
    out = {
        "hypothesis": "H-XAU_ALLIN_COMPOUND",
        "source": f"MT5 export {manifest['company']} {manifest['server']} {manifest['symbol']}",
        "server_offset_hours": manifest["server_offset_hours"],
        "ticks": len(ticks),
        "from": day(int(ticks.t_ns[0])),
        "to": day(int(ticks.t_ns[-1])),
        "verdict": "REJECTED" if rejected else "NOT_REJECTED_NEEDS_FORWARD_TEST",
        "runs": runs,
    }
    path = ROOT / "research/experiments/xau_allin_compound.json"
    path.write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
    print(f"{out['source']}, {out['ticks']} ticks, {out['from']} to {out['to']}\n")
    print(
        "| target $/oz | attempts | reached 1000 $ | wiped out | mean final equity | min to goal | min to wipe |"
    )
    print("|---|---|---|---|---|---|---|")
    for r in runs:
        print(
            f"| {r['rule']['target_usd_per_oz']} | {r['attempts']} | {r['reached_goal']} | {r['wiped_out']} "
            f"| {r['mean_final_equity_usd']:.2f} | {r['median_minutes_to_goal']} | {r['median_minutes_to_wipe']} |"
        )
    print(f"\nverdict: {out['verdict']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
