"""Replay H-XAU_PYRAMID_UNLIMITED: one attempt per quoted hour, goals 100 and 400 USD.

Run: python scripts/run_xau_pyramid_unlimited.py <export dir>
"""

from __future__ import annotations

import json
import statistics
import sys
from dataclasses import asdict, replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dualquant.data.xau_ticks import read_mt5_dir  # noqa: E402
from dualquant.simulation.allin_compound import hourly_starts  # noqa: E402
from dualquant.simulation.pyramid_unlimited import PyramidRule, run_pyramid  # noqa: E402


def main() -> int:
    ticks, manifest = read_mt5_dir(Path(sys.argv[1]))
    starts = hourly_starts(ticks.t_ns)
    runs = []
    for goal in (100.0, 400.0):
        rule = replace(PyramidRule(), goal_usd=goal)
        res = [run_pyramid(ticks.t_ns, ticks.bid, ticks.ask, s, rule) for s in starts]
        goals = [(s, r) for s, r in zip(starts, res, strict=True) if r[0] == "goal"]
        secs = [(ticks.t_ns[r[2]] - ticks.t_ns[s]) / 1e9 for s, r in goals]
        runs.append(
            {
                "rule": asdict(rule),
                "attempts": len(res),
                "reached_goal": len(goals),
                "wiped_out": sum(r[0] == "wiped" for r in res),
                "mean_final_equity_usd": statistics.fmean(r[1] for r in res),
                "median_seconds_to_goal": statistics.median(secs) if secs else None,
                "median_usd_per_second_of_successes": statistics.median(
                    (r[1] - rule.deposit_usd) / max(x, 1.0) for (_, r), x in zip(goals, secs, strict=True)
                )
                if goals
                else None,
            }
        )
    rejected = all(r["mean_final_equity_usd"] <= PyramidRule().deposit_usd for r in runs)
    out = {
        "hypothesis": "H-XAU_PYRAMID_UNLIMITED",
        "source": f"MT5 export {manifest['company']} {manifest['symbol']}",
        "ticks": len(ticks),
        "verdict": "REJECTED" if rejected else "NOT_REJECTED_NEEDS_FORWARD_TEST",
        "runs": runs,
    }
    (ROOT / "research/experiments/xau_pyramid_unlimited.json").write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
