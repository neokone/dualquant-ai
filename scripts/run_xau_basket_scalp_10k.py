"""Replay H-XAU_BASKET_SCALP_10K on an MT5 tick export (pre-registered, four variants).

Same rule as H-XAU_BASKET_SCALP at the size of Roi's Dukascopy demo and of the TikTok live:
10 000 USD, 0.10 lot (10 oz) per position, up to 5, +20 USD basket target. Variants: leverage
20 (specification maximum) and 100 (retail broker), each with a 100 USD basket stop and with no
stop (broker 50 % stop-out only). Each runs with no commission and with the measured Dukascopy
commission of 40 USD per lot round trip.

Run: python scripts/run_xau_basket_scalp_10k.py <export dir>
Output: research/experiments/xau_basket_scalp_10k.json and a Markdown table on stdout.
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

BASE = BasketRule(capital_usd=10_000.0, oz_per_position=10.0, target_usd=20.0)
VARIANTS = {
    f"lev{lev}_{'stop_100_usd' if stop else 'no_stop'}": replace(BASE, leverage=float(lev), stop_usd=stop)
    for lev in (20, 100)
    for stop in (100.0, None)
}
COMMISSIONS = (0.0, 40.0)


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
    cap = BASE.capital_usd

    def alive(r: dict) -> bool:
        return r["final_equity_usd"] > cap and r["ruined_on"] is None and r["stop_outs"] == 0

    free = [r for r in runs if r["commission_per_lot_rt"] == 0.0]
    paid = {r["variant"]: r for r in runs if r["commission_per_lot_rt"] > 0.0}
    winners = [r["variant"] for r in free if alive(r)]
    exploitable = [v for v in winners if alive(paid[v])]
    verdict = "REJECTED" if not exploitable else "NOT_REJECTED_NEEDS_FORWARD_TEST"
    out = {
        "hypothesis": "H-XAU_BASKET_SCALP_10K",
        "source": f"MT5 export {manifest['company']} {manifest['server']} {manifest['symbol']}",
        "server_offset_hours": manifest["server_offset_hours"],
        "ticks": len(ticks),
        "from": day(int(ticks.t_ns[0])),
        "to": day(int(ticks.t_ns[-1])),
        "winning_without_commission": winners,
        "winning_with_dukascopy_commission": exploitable,
        "verdict": verdict,
        "runs": runs,
    }
    path = ROOT / "research/experiments/xau_basket_scalp_10k.json"
    path.write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
    print(f"{out['source']}, {out['ticks']} ticks, {out['from']} to {out['to']}\n")
    print(
        "| variant | commission/lot | final equity | baskets | wins | stops | stop-outs | ruined | worst basket | USD/s |"
    )
    print("|---|---|---|---|---|---|---|---|---|---|")
    for r in runs:
        print(
            f"| {r['variant']} | {r['commission_per_lot_rt']} | {r['final_equity_usd']} | {r['baskets']} "
            f"| {r['wins']} | {r['stops']} | {r['stop_outs']} | {r['ruined_on']} | {r['worst_basket_usd']} "
            f"| {r['net_usd_per_market_second']:.5f} |"
        )
    print(f"\nverdict: {verdict}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
