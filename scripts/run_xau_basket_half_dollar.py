"""Replay H-XAU_BASKET_HALF_DOLLAR: five 0.01-lot gold positions together, all closed at +0.5 USD.

Run: python scripts/run_xau_basket_half_dollar.py <export dir>
Output: research/experiments/xau_basket_half_dollar.json and a Markdown table on stdout.
"""

from __future__ import annotations

import json
import sys
from dataclasses import asdict, replace
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dualquant.data.xau_ticks import read_mt5_dir  # noqa: E402
from dualquant.simulation.basket_scalp import BasketRule, replay_basket  # noqa: E402

BASE = BasketRule(
    capital_usd=200.0, leverage=500.0, oz_per_position=1.0, max_positions=5, add_every_s=0.0, target_usd=0.5
)
VARIANTS = {"stop_5_usd": replace(BASE, stop_usd=5.0), "no_stop": replace(BASE, stop_usd=None)}


def day(t_ns: int) -> str:
    return datetime.fromtimestamp(t_ns / 1e9, UTC).strftime("%Y-%m-%d")


def main() -> int:
    ticks, manifest = read_mt5_dir(Path(sys.argv[1]))
    runs = []
    for name, rule in VARIANTS.items():
        for fee in (0.0, 40.0):
            r = replay_basket(ticks.t_ns, ticks.bid, ticks.ask, replace(rule, commission_per_lot_rt=fee))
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
                    "market_seconds": r.market_seconds,
                    "net_usd_per_market_second": (r.equity_usd - rule.capital_usd) / max(r.market_seconds, 1),
                    "worst_basket_usd": round(min((p for _, p in r.closes), default=0.0), 2),
                }
            )
    free = [r for r in runs if r["commission_per_lot_rt"] == 0.0]
    rejected = all(r["final_equity_usd"] <= BASE.capital_usd or r["ruined_on"] for r in free)
    out = {
        "hypothesis": "H-XAU_BASKET_HALF_DOLLAR",
        "source": f"MT5 export {manifest['company']} {manifest['server']} {manifest['symbol']}",
        "ticks": len(ticks),
        "verdict": "REJECTED" if rejected else "NOT_REJECTED_NEEDS_FORWARD_TEST",
        "runs": runs,
    }
    (ROOT / "research/experiments/xau_basket_half_dollar.json").write_text(json.dumps(out, indent=1) + "\n")
    print("| variant | commission/lot | final equity | baskets | wins | stops | stop-outs | ruined | USD/s |")
    print("|---|---|---|---|---|---|---|---|---|")
    for r in runs:
        print(
            f"| {r['variant']} | {r['commission_per_lot_rt']} | {r['final_equity_usd']} | {r['baskets']} | "
            f"{r['wins']} | {r['stops']} | {r['stop_outs']} | {r['ruined_on']} | "
            f"{r['net_usd_per_market_second']:.5f} |"
        )
    print(f"\nverdict: {out['verdict']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
