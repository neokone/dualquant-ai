"""Queue-aware market-making backtest of H-MM_GLFT on MEXC Futures BTC_USDT (hftbacktest).

Quotes both sides around a reservation price skewed by inventory (Avellaneda and Stoikov 2008;
Guéant, Lehalle and Fernandez-Tapia 2013), refreshed every 100 ms, post-only (GTX) limit
orders of one contract, inventory capped. Fills come from hftbacktest's exchange model: full
L2 book from Tardis, a probabilistic queue position (power 3), no partial fill, constant order
latency, maker 0.01 % / taker 0.04 % fees.

Development days choose (half_spread, skew) for each latency; test days are evaluated once.
Output: research/experiments/mm_glft_results.json (net PnL in USDT per contract quoted).
"""

from __future__ import annotations

import hashlib
import json
import sys
from itertools import product
from pathlib import Path

import numpy as np
from hftbacktest import BUY, GTX, LIMIT, SELL, BacktestAsset, HashMapMarketDepthBacktest
from hftbacktest.data.utils import tardis
from numba import njit

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data/external/tardis/mexc-futures"
CACHE = ROOT / "data/external/hbt"
DEV = ("2026-07-01", "2026-08-01")
TEST = ("2026-09-01", "2026-10-01")
TICK, LOT, CONTRACT = 0.1, 1.0, 0.0001  # MEXC BTC_USDT: 0.1 USDT tick, 1 contract = 0.0001 BTC
MAKER, TAKER = 0.0001, 0.0004
GRID = list(product((1, 2, 5, 10, 20, 50), (0.0, 0.5, 1.0, 2.0)))  # half-spread ticks, skew ticks/contract
LATENCIES_MS = (5, 400)  # same AWS region as the venue / measured from this container
MAX_POS = 10.0  # contracts (0.001 BTC, about 60 USD)


def events(day: str) -> Path:
    out = CACHE / f"mexc_btc_usdt_{day}.npz"
    if not out.exists():
        CACHE.mkdir(parents=True, exist_ok=True)
        tardis.convert(
            [
                str(DATA / "trades" / day / "BTC_USDT.csv.gz"),
                str(DATA / "incremental_book_L2" / day / "BTC_USDT.csv.gz"),
            ],
            output_filename=str(out),
            buffer_size=200_000_000,
        )
    return out


@njit
def quote_loop(hbt, half_spread, skew, max_pos):  # type: ignore[no-untyped-def]
    order_qty = 1.0
    out = np.zeros(4)  # equity at end, position, trades, max abs position
    while hbt.elapse(100_000_000) == 0:  # 100 ms
        hbt.clear_inactive_orders(0)
        depth = hbt.depth(0)
        bb, ba = depth.best_bid_tick, depth.best_ask_tick
        if bb <= 0 or ba <= bb or ba > 10_000_000_000:
            continue
        pos = hbt.position(0)
        out[3] = max(out[3], abs(pos))
        reservation = (bb + ba) / 2.0 - skew * pos
        bid = min(int(np.floor(reservation - half_spread)), bb)
        ask = max(int(np.ceil(reservation + half_spread)), ba)
        orders = hbt.orders(0)
        has_bid, has_ask = False, False
        values = orders.values()
        while values.has_next():
            o = values.get()
            if o.side == BUY:
                if o.price_tick == bid:
                    has_bid = True
                elif o.cancellable:
                    hbt.cancel(0, o.order_id, False)
            elif o.side == SELL:
                if o.price_tick == ask:
                    has_ask = True
                elif o.cancellable:
                    hbt.cancel(0, o.order_id, False)
        if not has_bid and pos < max_pos and bid not in orders:
            hbt.submit_buy_order(0, bid, bid * depth.tick_size, order_qty, GTX, LIMIT, False)
        if not has_ask and pos > -max_pos and ask not in orders:
            hbt.submit_sell_order(0, ask, ask * depth.tick_size, order_qty, GTX, LIMIT, False)
    depth = hbt.depth(0)
    mid = (depth.best_bid + depth.best_ask) / 2.0
    sv = hbt.state_values(0)
    out[0] = sv.balance + hbt.position(0) * mid * 0.0001 - sv.fee
    out[1] = hbt.position(0)
    out[2] = sv.num_trades
    return out


def run(day: str, half_spread: float, skew: float, latency_ms: int, maker: float = MAKER) -> dict[str, float]:
    lat_ns = int(latency_ms * 1e6 / 2)  # one way: entry and response
    asset = (
        BacktestAsset()
        .data([str(events(day))])
        .linear_asset(CONTRACT)
        .constant_order_latency(lat_ns, lat_ns)
        .power_prob_queue_model(3.0)
        .no_partial_fill_exchange()
        .trading_value_fee_model(maker, TAKER)
        .tick_size(TICK)
        .lot_size(LOT)
        .last_trades_capacity(0)
    )
    hbt = HashMapMarketDepthBacktest([asset])
    equity, pos, trades, max_pos = quote_loop(hbt, half_spread, skew, MAX_POS)
    hbt.close()
    return {
        "net_usdt": round(float(equity), 6),
        "end_position": float(pos),
        "trades": int(trades),
        "max_abs_position": float(max_pos),
    }


def main() -> int:
    digest = hashlib.sha256()
    for split in DEV + TEST:
        for kind in ("trades", "incremental_book_L2"):
            digest.update((DATA / kind / split / "BTC_USDT.csv.gz").read_bytes())
    rows = []
    for latency in LATENCIES_MS:
        for half_spread, skew in GRID:
            row = {"latency_ms": latency, "half_spread_ticks": half_spread, "skew_ticks_per_contract": skew}
            for day in DEV:
                row[day] = run(day, half_spread, skew, latency)
            row["dev_net_usdt"] = round(sum(row[d]["net_usdt"] for d in DEV), 6)
            rows.append(row)
            print(json.dumps(row), flush=True)
    chosen = {}
    for latency in LATENCIES_MS:
        best = max((r for r in rows if r["latency_ms"] == latency), key=lambda r: r["dev_net_usdt"])
        test = {d: run(d, best["half_spread_ticks"], best["skew_ticks_per_contract"], latency) for d in TEST}
        chosen[str(latency)] = {
            **best,
            "test": test,
            "test_net_usdt": round(sum(t["net_usdt"] for t in test.values()), 6),
        }
        print("chosen", latency, json.dumps(chosen[str(latency)]), flush=True)
    out = ROOT / "research/experiments/mm_glft_results.json"
    out.write_text(
        json.dumps({"data_sha256": digest.hexdigest(), "grid": rows, "chosen": chosen}, indent=1) + "\n"
    )
    print("written", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
