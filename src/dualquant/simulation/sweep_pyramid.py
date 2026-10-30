"""Liquidity-sweep entry with a fixed stop and pyramiding on gain (H-XAU_SWEEP_PYRAMID_REPLAY):
the entry of Roi's third video with a bounded loss. Fills at the recorded bid/ask after a latency."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

SEC = 1_000_000_000
MIN = 60 * SEC


@dataclass(frozen=True, slots=True)
class SweepRule:
    lookback_bars: int = 20
    target_r: float = 2.0
    add_at_r: tuple[float, ...] = (1.0, 1.5)
    max_hold_s: float = 900.0
    latency_ms: float = 100.0
    commission_per_oz_side: float = 0.20
    flip: bool = False  # placebo: trade against the signal
    bar_s: int = 60
    min_stop_spreads: float = 0.0  # risk distance at least this many entry spreads


@dataclass(frozen=True, slots=True)
class Trade:
    entry_ns: int
    exit_ns: int
    side: int
    r_usd: float
    units: int
    pnl_per_oz: float  # net, per oz of each unit, summed over units
    outcome: str


def minute_bars(t_ns: np.ndarray, mid: np.ndarray, bar_s: int = 60) -> tuple[np.ndarray, ...]:
    """(bar start ns, high, low, close) of every UTC ``bar_s`` bar that has at least one tick."""
    step = bar_s * SEC
    m = t_ns // step
    starts = np.flatnonzero(np.r_[True, m[1:] != m[:-1]])
    ends = np.r_[starts[1:], len(t_ns)]
    hi = np.maximum.reduceat(mid, starts)
    lo = np.minimum.reduceat(mid, starts)
    close = mid[ends - 1]
    return m[starts] * step, hi, lo, close


def run_sweeps(t_ns: np.ndarray, bid: np.ndarray, ask: np.ndarray, rule: SweepRule) -> list[Trade]:
    mid = (bid + ask) / 2
    bar_t, hi, lo, close = minute_bars(t_ns, mid, rule.bar_s)
    bar = rule.bar_s * SEC
    lat = int(rule.latency_ms * 1e6)
    trades: list[Trade] = []
    busy_until = -1
    n = len(t_ns)
    for b in range(rule.lookback_bars, len(bar_t)):
        if bar_t[b] - bar_t[b - rule.lookback_bars] > (rule.lookback_bars + 5) * bar:
            continue  # window spans the daily break or a weekend
        bar_end = int(bar_t[b]) + bar
        if bar_end <= busy_until:
            continue
        low20 = lo[b - rule.lookback_bars : b].min()
        high20 = hi[b - rule.lookback_bars : b].max()
        if lo[b] < low20 < close[b]:
            side, extreme = 1, lo[b]
        elif hi[b] > high20 > close[b]:
            side, extreme = -1, hi[b]
        else:
            continue
        i = int(np.searchsorted(t_ns, bar_end + lat))
        if i >= n or t_ns[i] - bar_end > bar:
            continue
        spread = float(ask[i] - bid[i])
        r = abs(float(ask[i] if side > 0 else bid[i]) - (extreme - side * spread))
        r = max(r, rule.min_stop_spreads * spread)
        if rule.flip:  # placebo: same risk distance, opposite direction
            side = -side
        entry = float(ask[i] if side > 0 else bid[i])
        trade = _manage(
            t_ns, bid, ask, i=i, side=side, entry=entry, stop=entry - side * r, r=r, lat=lat, rule=rule
        )
        trades.append(trade)
        busy_until = trade.exit_ns
    return trades


def _manage(
    t_ns: np.ndarray,
    bid: np.ndarray,
    ask: np.ndarray,
    *,
    i: int,
    side: int,
    entry: float,
    stop: float,
    r: float,
    lat: int,
    rule: SweepRule,
) -> Trade:
    exit_px = bid if side > 0 else ask
    fill_px = ask if side > 0 else bid
    entries = [entry]
    target = entry + side * rule.target_r * r
    deadline = int(t_ns[i]) + int(rule.max_hold_s * SEC)
    n = len(t_ns)
    k = i + 1
    outcome = "timeout"
    while k < n:
        p = float(exit_px[k])
        if t_ns[k] >= deadline:
            outcome = "timeout"
            break
        if side * (p - stop) <= 0:
            outcome = "stop"
            break
        if side * (p - target) >= 0:
            outcome = "target"
            break
        added = len(entries) - 1
        if added < len(rule.add_at_r) and side * (p - entry) >= rule.add_at_r[added] * r:
            j = int(np.searchsorted(t_ns, t_ns[k] + lat))
            if j < n:
                entries.append(float(fill_px[j]))
                stop = entry  # break-even for every unit
        k += 1
    k = min(int(np.searchsorted(t_ns, t_ns[min(k, n - 1)] + lat)), n - 1)
    out = float(exit_px[k])
    gross = sum(side * (out - e) for e in entries)
    net = gross - 2 * rule.commission_per_oz_side * len(entries)
    return Trade(int(t_ns[i]), int(t_ns[k]), side, r, len(entries), net, outcome)
