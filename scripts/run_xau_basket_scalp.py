"""Replay H-XAU_BASKET_SCALP on an MT5 tick export (pre-registered rule, two variants).

Variants (research/hypotheses/H-XAU_BASKET_SCALP.yaml): a 10 USD basket stop, and no stop at
all (only the broker's 50 % stop-out). Each runs with no commission and with 7 USD per lot
round trip. Starting capital 100 USD, leverage 1:500.

Run: python scripts/run_xau_basket_scalp.py <export dir> (after scripts/measure_mt5_offset.py)
Output: research/experiments/xau_basket_scalp.json and a Markdown table on stdout.
"""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from dataclasses import asdict, replace
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dualquant.data.xau_ticks import read_mt5_dir  # noqa: E402
from dualquant.simulation.basket_scalp import BasketRule, replay_basket  # noqa: E402

VARIANTS = {"stop_10_usd": BasketRule(), "no_stop_broker_stop_out_50pct": BasketRule(stop_usd=None)}
COMMISSIONS = (0.0, 7.0)


def day(t_ns: int) -> str:
    return datetime.fromtimestamp(t_ns / 1e9, UTC).strftime("%Y-%m-%d")


def main() -> int:
    ticks, manifest = read_mt5_dir(Path(sys.argv[1]))
    runs = []
    for name, rule in VARIANTS.items():
        for fee in COMMISSIONS:
            r = replay_basket(ticks.t_ns, ticks.bid, ticks.ask, replace(rule, commission_per_lot_rt=fee))
            by_day: dict[str, float] = defaultdict(float)
            for t, pnl in r.closes:
                by_day[day(t)] += pnl
            runs.append(
                {
                    "variant": name,
                    "commission_per_lot_rt": fee,
                    "rule": asdict(replace(rule, commission_per_lot_rt=fee)),
                    "final_equity_usd": round(r.equity_usd, 2),
                    "baskets": r.baskets,
                    "wins": r.wins,
                    "stops": r.stops,
                    "stop_outs": r.stop_outs,
                    "ruined_on": day(r.ruined_at_ns) if r.ruined_at_ns is not None else None,
                    "max_drawdown_usd": round(r.max_drawdown_usd, 2),
                    "commission_usd": round(r.commission_usd, 2),
                    "market_seconds": r.market_seconds,
                    "net_usd_per_market_second": (r.equity_usd - rule.capital_usd) / max(r.market_seconds, 1),
                    "worst_basket_usd": round(min((p for _, p in r.closes), default=0.0), 2),
                    "pnl_by_day_usd": {k: round(v, 2) for k, v in sorted(by_day.items())},
                }
            )
    a, b = runs[0], runs[2]  # no-commission runs: the favourable case decides
    cap = BasketRule().capital_usd
    rejected = a["final_equity_usd"] <= cap or b["final_equity_usd"] <= cap or b["ruined_on"] is not None
    out = {
        "hypothesis": "H-XAU_BASKET_SCALP",
        "source": f"MT5 export {manifest['company']} {manifest['server']} {manifest['symbol']}",
        "server_offset_hours": manifest["server_offset_hours"],
        "ticks": len(ticks),
        "from": day(int(ticks.t_ns[0])),
        "to": day(int(ticks.t_ns[-1])),
        "verdict": "REJECTED" if rejected else "NOT_REJECTED_NEEDS_FORWARD_TEST",
        "runs": runs,
    }
    path = ROOT / "research/experiments/xau_basket_scalp.json"
    path.write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
    print(f"{out['source']}, {out['ticks']} ticks, {out['from']} to {out['to']}\n")
    print(
        "| variant | commission/lot | final equity | baskets | wins | stops | stop-outs | ruined | worst basket |"
    )
    print("|---|---|---|---|---|---|---|---|---|")
    for r in runs:
        print(
            f"| {r['variant']} | {r['commission_per_lot_rt']} | {r['final_equity_usd']} | {r['baskets']} "
            f"| {r['wins']} | {r['stops']} | {r['stop_outs']} | {r['ruined_on']} | {r['worst_basket_usd']} |"
        )
    print(f"\nverdict: {out['verdict']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
