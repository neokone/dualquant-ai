"""Event-driven Avellaneda-Stoikov / GLFT market maker with OFI protection (H-MM_AS_OFI,
H-MM_SPOT_MEXC), backtested in hftbacktest with a queue model and constant order latency.

At every book event the loop updates the order flow imbalance of Cont, Kukanov and Stoikov
(2014) from the best bid and ask, decayed with a 1 s time constant and normalised by the
decayed top-of-book depth; the volatility of the 1 s mid change (ticks, EWMA); and the GLFT
closed form (Guéant, Lehalle, Fernandez-Tapia 2013, as written in hftbacktest's tutorial):

    half_spread = c1 + c2 * sigma / 2,    skew = c2 * sigma,
    c1 = log(1 + gamma / k) / gamma,      c2 = sqrt(gamma / (2 A k) * (1 + gamma / k) ** (k / gamma + 1))

with the trade intensity lambda(delta) = A exp(-k delta) fitted on the development days. The
fair price is the mid plus ``ofi_weight`` times the OFI forecast of the next-second mid change
(a slope also fitted on the development days); the reservation price subtracts skew times the
inventory. With ``pull`` on, the side the forecast says is about to be run over is not quoted.

Every new quote goes through the Rust level-1 inventory guard (``native/dq_core/src/mm.rs``,
called from numba through its C ABI): worst-case inventory with every open order, size,
notional, 50 bp collar, order rate. The same guard is the autonomous kill switch: beyond 12
contracts or a 30 USDT drawdown from the peak it latches, the loop cancels every quote, flattens
with IOC orders until the position is zero (fills of quotes still in flight included) and stops
quoting for the day. A new order counts as working from its submission (hftbacktest shows it
with status NONE and request NEW until the ack), and a side is requoted only once its previous
quote is gone, so latency can never stack two quotes on one side.

Outputs per run: net PnL, fees, fills, maker volume, kill events, the fill list (for spread
capture and markouts) and equity every second (for the per-minute Sharpe ratio).
"""

# ruff: noqa: RUF046, PLR0917  (numba kernels: explicit int casts and positional arrays)

from __future__ import annotations

import ctypes
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from hftbacktest import (
    BUY,
    FILLED,
    GTX,
    LIMIT,
    NEW,
    NONE,
    BacktestAsset,
    HashMapMarketDepthBacktest,
)
from hftbacktest.order import IOC
from numba import njit

ROOT = Path(__file__).resolve().parents[2]
SCALE = 100_000_000
_LIB = ctypes.CDLL(str(ROOT / "native/dq_core/target/release/libdq_core.so"))
_LIB.dq_abi_version.restype = ctypes.c_uint32
assert _LIB.dq_abi_version() == 2, "rebuild native/dq_core (cargo build --release)"
# pointers passed as int64 addresses: numba can call these without ctypes structures
dq_mm_guard = _LIB.dq_mm_guard
dq_mm_guard.argtypes = [ctypes.c_int64, ctypes.c_int64]
dq_mm_guard.restype = ctypes.c_uint32
dq_mm_check = _LIB.dq_mm_check
dq_mm_check.argtypes = [ctypes.c_int64] * 6
dq_mm_check.restype = ctypes.c_uint32

SEC = 1_000_000_000
MAX_FILLS = 400_000
MAX_SECONDS = 90_000


@dataclass(frozen=True, slots=True)
class Instrument:
    name: str
    tick: float
    lot: float
    contract: float  # base units per lot (linear asset multiplier)
    order_lots: float
    max_inventory_lots: float
    kill_inventory_lots: float
    kill_drawdown: float  # quote currency
    taker_fee: float
    requote_tolerance: float = 0.0  # keep a quote within this fraction of the half spread


def asset(
    path: Path, inst: Instrument, latency_ms: float, maker: float, trades_capacity: int = 0
) -> BacktestAsset:
    lat = int(latency_ms * 1e6 / 2)  # one way: order entry, then response
    return (
        BacktestAsset()
        .data([str(path)])
        .linear_asset(inst.contract)
        .constant_order_latency(lat, lat)
        .power_prob_queue_model(3.0)
        .no_partial_fill_exchange()
        .trading_value_fee_model(maker, inst.taker_fee)
        .tick_size(inst.tick)
        .lot_size(inst.lot)
        .last_trades_capacity(trades_capacity)
    )


# --------------------------------------------------------------------------------------------
# calibration on development days: trade arrival depth, 1 s mids and OFI
# --------------------------------------------------------------------------------------------


@njit
def _calibrate(hbt, depth_hist, mids, ofis):  # type: ignore[no-untyped-def]
    t0 = -1
    prev_bb, prev_ba, prev_bq, prev_aq = 0, 0, 0.0, 0.0
    ofi, dep, last_ts = 0.0, 0.0, 0
    mid_prev = 0.0
    while hbt.wait_next_feed(False, SEC) != 1:
        now = hbt.current_timestamp
        if t0 < 0:
            t0 = now
        trades = hbt.last_trades(0)
        depth = hbt.depth(0)
        bb, ba = depth.best_bid_tick, depth.best_ask_tick
        if bb <= 0 or ba <= bb or ba > 10_000_000_000:
            hbt.clear_last_trades(0)
            continue
        if mid_prev > 0:
            for i in range(len(trades)):
                d = abs(trades[i].px / depth.tick_size - mid_prev)
                b = int(d)
                if b < len(depth_hist):
                    depth_hist[b] += 1
        hbt.clear_last_trades(0)
        bq, aq = depth.bid_qty_at_tick(bb), depth.ask_qty_at_tick(ba)
        if prev_bb > 0:
            e = bq * (bb >= prev_bb) - prev_bq * (bb <= prev_bb)
            e += prev_aq * (ba >= prev_ba) - aq * (ba <= prev_ba)
            decay = math.exp(-(now - last_ts) / SEC)
            ofi = ofi * decay + e
            dep = dep * decay + (1 - decay) * (bq + aq) / 2 if dep > 0 else (bq + aq) / 2
        prev_bb, prev_ba, prev_bq, prev_aq, last_ts = bb, ba, bq, aq, now
        mid_prev = (bb + ba) / 2.0
        s = (now - t0) // SEC
        if s < len(mids):
            mids[s] = mid_prev
            ofis[s] = ofi / dep if dep > 0 else 0.0
    return (last_ts - t0) / SEC


@dataclass(frozen=True, slots=True)
class Calibration:
    A: float  # trades per second reaching one tick from the mid
    k: float  # per tick
    sigma: float  # ticks per sqrt(second)
    ofi_slope: float  # next-second mid change (ticks) per unit of normalised OFI
    seconds: float


def calibrate(paths: list[Path], inst: Instrument) -> Calibration:
    hist = np.zeros(2_000, np.int64)
    dmid, dofi, total = [], [], 0.0
    for p in paths:
        hbt = HashMapMarketDepthBacktest([asset(p, inst, 0.0, 0.0, trades_capacity=100_000)])
        mids, ofis = np.full(MAX_SECONDS, np.nan), np.full(MAX_SECONDS, np.nan)
        total += _calibrate(hbt, hist, mids, ofis)
        hbt.close()
        mids = _ffill(mids)
        dmid.append(np.diff(mids))
        dofi.append(ofis[:-1])
    dm, do = np.concatenate(dmid), np.concatenate(dofi)
    ok = np.isfinite(dm) & np.isfinite(do)
    slope = float(np.polyfit(do[ok], dm[ok], 1)[0])
    sigma = float(np.nanstd(dm))
    tail = np.cumsum(hist[::-1])[::-1].astype(float) / total  # lambda(delta): rate of trades at >= delta
    deltas = np.arange(1, len(tail))
    use = (tail[1:] > 0) & (np.cumsum(hist[::-1])[::-1][1:] >= 50)
    kk, log_a = np.polyfit(deltas[use], np.log(tail[1:][use]), 1)
    return Calibration(float(math.exp(log_a)), float(-kk), sigma, slope, total)


def _ffill(x: np.ndarray) -> np.ndarray:
    idx = np.where(np.isfinite(x), np.arange(len(x)), 0)
    np.maximum.accumulate(idx, out=idx)
    out = x[idx]
    out[: np.argmax(np.isfinite(x))] = np.nan
    return out


def glft_coefficients(gamma: float, A: float, k: float) -> tuple[float, float]:
    c1 = math.log(1 + gamma / k) / gamma
    c2 = math.sqrt(gamma / (2 * A * k) * (1 + gamma / k) ** (k / gamma + 1))
    return c1, c2


# --------------------------------------------------------------------------------------------
# quoting loop
# --------------------------------------------------------------------------------------------


@njit
def _quote(  # type: ignore[no-untyped-def]  # noqa: PLR0912, PLR0915
    hbt, params, lim, st, fills, mids_100ms, equity_1s, out, rej_hist, lead_t, lead_m
):
    c1, c2, sigma0, ofi_slope, ofi_w, pull = params[0], params[1], params[2], params[3], params[4], params[5]
    order_qty, contract, min_requote, tol = params[6], params[7], params[8], params[9]
    lead_w, lead_pull, lead_hl = params[10], params[11], params[12]
    has_lead = len(lead_t) > 0
    lead_j, lead_ewma, lead_last, lead_s = -1, 0.0, 0, 0.0
    lim_p, st_p = lim.ctypes.data, st.ctypes.data
    t0 = -1
    prev_bb, prev_ba, prev_bq, prev_aq = 0, 0, 0.0, 0.0
    ofi, dep, last_ts, last_quote = 0.0, 0.0, 0, 0
    var, last_sec_mid, sec_idx = sigma0 * sigma0, 0.0, -1
    next_id, n_fills, kills, halted = 1, 0, 0, False
    maker_value, rejected = 0.0, 0
    while hbt.wait_next_feed(False, SEC) != 1:
        now = hbt.current_timestamp
        if t0 < 0:
            t0 = now
        depth = hbt.depth(0)
        bb, ba = depth.best_bid_tick, depth.best_ask_tick
        if bb <= 0 or ba <= bb or ba > 10_000_000_000:
            continue
        tick = depth.tick_size
        mid = (bb + ba) / 2.0
        bq, aq = depth.bid_qty_at_tick(bb), depth.ask_qty_at_tick(ba)
        if prev_bb > 0:
            e = bq * (bb >= prev_bb) - prev_bq * (bb <= prev_bb)
            e += prev_aq * (ba >= prev_ba) - aq * (ba <= prev_ba)
            decay = math.exp(-(now - last_ts) / SEC)
            ofi = ofi * decay + e
            dep = dep * decay + (1 - decay) * (bq + aq) / 2 if dep > 0 else (bq + aq) / 2
        prev_bb, prev_ba, prev_bq, prev_aq, last_ts = bb, ba, bq, aq, now
        # volatility of the 1 s mid change, EWMA with a 5 min half-life
        s = (now - t0) // SEC
        if s != sec_idx:
            if sec_idx >= 0 and last_sec_mid > 0:
                gap = max(1, s - sec_idx)
                var += (1 - 0.5 ** (gap / 300.0)) * ((mid - last_sec_mid) ** 2 / gap - var)
            last_sec_mid, sec_idx = mid, s
        # fills since the last event (each filled order is seen once, then cleared)
        orders = hbt.orders(0)
        open_buy, open_sell = 0.0, 0.0
        has_bid, has_ask, bid_px, ask_px, bid_id, ask_id = False, False, 0, 0, 0, 0
        bid_busy, ask_busy, flatten_busy = False, False, False
        values = orders.values()
        while values.has_next():
            o = values.get()
            if o.status == FILLED:
                if n_fills < len(fills):
                    fills[n_fills, 0] = o.exch_timestamp - t0  # exchange time of the fill
                    fills[n_fills, 1] = 1.0 if o.side == BUY else -1.0
                    fills[n_fills, 2] = o.exec_price_tick
                    fills[n_fills, 3] = mid  # mid when the fill is seen (after the latency)
                    fills[n_fills, 4] = 1.0 if o.time_in_force == GTX else 0.0
                    fills[n_fills, 5] = now - t0
                    n_fills += 1
                if o.time_in_force == GTX:
                    maker_value += o.exec_price_tick * tick * o.exec_qty * contract
            elif o.status == NEW or o.req == NEW:  # noqa: PLR1714 (numba scalars)
                # working: acknowledged, or a new order still travelling to the venue (status
                # NONE until its ack arrives one latency later), which can fill all the same
                if o.time_in_force == IOC:
                    flatten_busy = True
                elif o.side == BUY:
                    open_buy += o.leaves_qty
                    has_bid, bid_px, bid_id, bid_busy = True, o.price_tick, o.order_id, o.req != NONE
                else:
                    open_sell += o.leaves_qty
                    has_ask, ask_px, ask_id, ask_busy = True, o.price_tick, o.order_id, o.req != NONE
        hbt.clear_inactive_orders(0)
        sv = hbt.state_values(0)
        pos = hbt.position(0)
        equity = sv.balance + pos * mid * tick * contract - sv.fee
        if s < len(equity_1s):
            equity_1s[s] = equity
        if has_lead:
            # latest lead-venue mid received by now (causal), as a gap to the MEXC mid in ticks,
            # minus its exponential average: the move MEXC has not followed yet
            while lead_j + 1 < len(lead_t) and lead_t[lead_j + 1] <= now:
                lead_j += 1
            if lead_j >= 0:
                gap = lead_m[lead_j] / tick - mid
                if lead_last == 0:
                    lead_ewma = gap
                else:
                    lead_ewma += (1 - 0.5 ** ((now - lead_last) / lead_hl)) * (gap - lead_ewma)
                lead_last = now
                lead_s = gap - lead_ewma
        k100 = (now - t0) // 100_000_000
        if k100 < len(mids_100ms):
            mids_100ms[k100] = mid
        # level-1 guard state, fixed point
        st[0] = int(round(pos * SCALE))
        st[1] = int(round(open_buy * SCALE))
        st[2] = int(round(open_sell * SCALE))
        st[3] = int(round(mid * tick * SCALE))
        st[4] = int(round(equity * SCALE))
        if not halted and dq_mm_guard(lim_p, st_p) != 0:  # kill switch latched
            halted, kills = True, kills + 1
        if halted:
            # cancel every quote and flatten until flat: quotes still travelling can fill after
            # the kill, so the residual is re-flattened whenever no IOC is in flight
            if has_bid and not bid_busy:
                hbt.cancel(0, bid_id, False)
            if has_ask and not ask_busy:
                hbt.cancel(0, ask_id, False)
            if not flatten_busy and abs(pos) > 1e-6 * order_qty:
                if pos > 0:
                    hbt.submit_sell_order(0, next_id, (bb - 50) * tick, abs(pos), IOC, LIMIT, False)
                else:
                    hbt.submit_buy_order(0, next_id, (ba + 50) * tick, abs(pos), IOC, LIMIT, False)
                next_id += 1
            continue
        if now - last_quote < min_requote and has_bid and has_ask:
            continue
        last_quote = now
        sigma = math.sqrt(var)
        half = c1 + 0.5 * c2 * sigma
        skew = c2 * sigma
        pred = ofi_slope * (ofi / dep if dep > 0 else 0.0)
        q = pos / order_qty
        reservation = mid + ofi_w * pred - skew * q
        bid = min(int(math.floor(reservation - half)), bb)
        ask = max(int(math.ceil(reservation + half)), ba)
        want_bid = not (pull > 0 and pred < -0.5 * half)
        want_ask = not (pull > 0 and pred > 0.5 * half)
        if has_lead:
            reservation_lead = reservation + lead_w * lead_s
            bid = min(int(math.floor(reservation_lead - half)), bb)
            ask = max(int(math.ceil(reservation_lead + half)), ba)
            want_bid = want_bid and not (lead_pull > 0 and lead_s < -lead_pull * half)
            want_ask = want_ask and not (lead_pull > 0 and lead_s > lead_pull * half)
        # a side is requoted only once its previous quote is gone (cancel acknowledged or
        # filled): never two quotes on one side, whatever the latency
        if has_bid and not bid_busy and (not want_bid or abs(bid_px - bid) > tol * half):
            hbt.cancel(0, bid_id, False)
        if has_ask and not ask_busy and (not want_ask or abs(ask_px - ask) > tol * half):
            hbt.cancel(0, ask_id, False)
        if want_bid and not has_bid:
            qty_fx = int(round(order_qty * SCALE))
            r = dq_mm_check(lim_p, st_p, 1, int(round(bid * tick * SCALE)), qty_fx, now)
            if r == 0:
                hbt.submit_buy_order(0, next_id, bid * tick, order_qty, GTX, LIMIT, False)
                next_id += 1
            else:
                rejected += 1
                rej_hist[r] += 1
        if want_ask and not has_ask:
            qty_fx = int(round(order_qty * SCALE))
            r = dq_mm_check(lim_p, st_p, -1, int(round(ask * tick * SCALE)), qty_fx, now)
            if r == 0:
                hbt.submit_sell_order(0, next_id, ask * tick, order_qty, GTX, LIMIT, False)
                next_id += 1
            else:
                rejected += 1
                rej_hist[r] += 1
    sv = hbt.state_values(0)
    depth = hbt.depth(0)
    mid = (depth.best_bid_tick + depth.best_ask_tick) / 2.0 * depth.tick_size
    out[0] = sv.balance + hbt.position(0) * mid * contract - sv.fee
    out[1] = sv.fee
    out[2] = n_fills
    out[3] = maker_value
    out[4] = kills
    out[5] = rejected
    out[6] = hbt.position(0)
    out[7] = (last_ts - t0) / SEC
    return n_fills


def run(
    path: Path,
    inst: Instrument,
    cal: Calibration,
    *,
    gamma: float,
    ofi_weight: float,
    pull: int,
    latency_ms: float,
    maker: float,
    lead: tuple[np.ndarray, np.ndarray] | None = None,
    lead_weight: float = 0.0,
    pull_threshold: float = 0.0,
    lead_half_life_s: float = 60.0,
) -> dict[str, object]:
    """``lead``: (local receipt times in ns, mids) of a venue that leads, sorted by time; the
    reservation price moves by ``lead_weight`` times its unfollowed move and a side is pulled
    beyond ``pull_threshold`` times the half spread (H-MM_LEADLAG_OKX). None: no lead term."""
    c1, c2 = glft_coefficients(gamma, cal.A, cal.k)
    strategy = [c1, c2, cal.sigma, cal.ofi_slope, ofi_weight, float(pull)]
    params = np.array(
        [
            *strategy,
            inst.order_lots,
            inst.contract,
            10_000_000.0,
            inst.requote_tolerance,
            lead_weight,
            pull_threshold,
            lead_half_life_s * SEC,
        ]
    )
    lead_t, lead_m = lead if lead is not None else (np.zeros(0, np.int64), np.zeros(0))
    s = SCALE
    lim = np.array(
        [
            int(inst.order_lots * s),
            int(inst.max_inventory_lots * inst.order_lots * s),
            10**15,  # notional cap left to the inventory limit (contract value is tiny)
            50,
            50,  # quotes per second
            SEC,
            int(inst.kill_inventory_lots * inst.order_lots * s),
            int(inst.kill_drawdown * s),
        ],
        dtype=np.int64,
    )
    st = np.zeros(9, np.int64)
    fills = np.zeros((MAX_FILLS, 6))
    rej_hist = np.zeros(16)
    mids = np.full(MAX_SECONDS * 10, np.nan)
    eq = np.full(MAX_SECONDS, np.nan)
    out = np.zeros(8)
    hbt = HashMapMarketDepthBacktest([asset(path, inst, latency_ms, maker)])
    n = _quote(
        hbt,
        params,
        lim,
        st,
        fills,
        mids,
        eq,
        out,
        rej_hist,
        lead_t.astype(np.int64),
        lead_m.astype(np.float64),
    )
    hbt.close()
    ev = np.load(path)["data"]
    feed_latency = float(np.median(ev["local_ts"] - ev["exch_ts"]))  # to read the mid at exchange time
    return {
        "summary": out,
        "fills": fills[:n].copy(),
        "mids_100ms": mids,
        "equity_1s": eq,
        "reject_reasons": rej_hist,
        "feed_latency_ns": feed_latency,
    }


def metrics(res: dict[str, object], inst: Instrument, tick: float) -> dict[str, float]:
    """Spread capture and markouts per fill (ticks), per-minute Sharpe ratio, PnL split.

    Capture and markouts are measured from the fill's exchange time: the mids are recorded on
    the local clock, so the exchange time is shifted by the median feed latency of the file.
    """
    out = res["summary"]
    fills, mids, eq = res["fills"], _ffill(res["mids_100ms"]), _ffill(res["equity_1s"])
    m: dict[str, float] = {
        "net": round(float(out[0]), 6),
        "fees": round(float(out[1]), 6),
        "fills": int(out[2]),
        "maker_value": round(float(out[3]), 2),
        "kills": int(out[4]),
        "guard_rejects": int(out[5]),
        "reject_reasons": {str(i): int(v) for i, v in enumerate(res["reject_reasons"]) if v},
        "feed_latency_ms": round(res["feed_latency_ns"] / 1e6, 1),
        "end_position_lots": float(out[6]) / inst.order_lots,
    }
    maker = fills[fills[:, 4] == 1]
    if len(maker):
        side, px, t = maker[:, 1], maker[:, 2], maker[:, 0] + res["feed_latency_ns"]

        def mid_at(times: np.ndarray) -> np.ndarray:
            return mids[np.clip((times // 100_000_000).astype(int), 0, len(mids) - 1)]

        # the mid in force just before the fill: the 100 ms slot before the fill's slot
        mid0 = mid_at(t - 100_000_000)
        ok0 = np.isfinite(mid0)
        m["spread_capture_ticks"] = round(float(np.mean(side[ok0] * (mid0[ok0] - px[ok0]))), 4)
        for h in (1, 10, 60):
            later = mid_at(t + h * SEC)
            ok = np.isfinite(later)
            m[f"markout_{h}s_ticks"] = round(float(np.mean(side[ok] * (later[ok] - px[ok]))), 4)
        notional = inst.order_lots * inst.contract * tick
        m["spread_pnl"] = round(float(np.sum(side[ok0] * (mid0[ok0] - px[ok0])) * notional), 6)
    per_min = np.diff(eq[np.isfinite(eq)][::60])
    if len(per_min) > 2 and per_min.std() > 0:
        m["sharpe_per_minute"] = round(float(per_min.mean() / per_min.std()), 4)
        m["sharpe_annualised"] = round(float(per_min.mean() / per_min.std() * math.sqrt(525_600)), 2)
    else:
        m["sharpe_per_minute"], m["sharpe_annualised"] = 0.0, 0.0
    return m
