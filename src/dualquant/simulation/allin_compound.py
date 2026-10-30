"""All-in compounding replay (H-XAU_ALLIN_COMPOUND): the whole margin in one direction at the
broker's maximum leverage, closed on a small favourable move, the gain reinvested at once.

Fills at the recorded bid/ask (buys at the ask, sells at the bid), no latency, no slippage,
which favours the method. No stop: the account is wiped out when equity reaches 0 (Exness
stop-out at 0 % with negative-balance protection).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

SEC = 1_000_000_000
OZ_PER_LOT = 100.0


@dataclass(frozen=True, slots=True)
class AllInRule:
    deposit_usd: float = 20.0
    leverage: float = 2000.0
    margin_use: float = 0.9
    lookback_s: float = 60.0
    target_usd_per_oz: float = 1.0
    goal_usd: float = 1000.0


@dataclass(slots=True)
class Attempt:
    start_ns: int
    end_ns: int
    equity_usd: float
    trades: int
    outcome: str  # "goal", "wiped", "end_of_data"


def lots_for(equity: float, price: float, rule: AllInRule) -> float:
    """Largest 0.01-lot multiple whose margin fits ``margin_use`` of the equity (0 if none)."""
    lots = np.floor(equity * rule.margin_use * rule.leverage / (price * OZ_PER_LOT) * 100.0) / 100.0
    return float(lots) if lots >= 0.01 else 0.0


def run_attempt(t_ns: np.ndarray, bid: np.ndarray, ask: np.ndarray, start: int, rule: AllInRule) -> Attempt:
    mid = (bid + ask) / 2
    equity, trades, i, n = rule.deposit_usd, 0, start, len(t_ns)
    look = int(rule.lookback_s * SEC)
    while i < n:
        j = int(np.searchsorted(t_ns, t_ns[i] - look))
        move = mid[i] - mid[j]
        if move == 0 or t_ns[i] - t_ns[j] < look // 2:
            i += 1
            continue
        side = 1 if move > 0 else -1
        lots = lots_for(equity, mid[i], rule)
        if lots == 0.0:
            return Attempt(int(t_ns[start]), int(t_ns[i]), equity, trades, "wiped")
        oz = lots * OZ_PER_LOT
        entry = ask[i] if side > 0 else bid[i]
        exit_px = bid if side > 0 else ask
        k = i + 1
        while k < n:
            pnl = side * (exit_px[k] - entry) * oz
            if side * (exit_px[k] - entry) >= rule.target_usd_per_oz:
                break
            if equity + pnl <= 0.0:
                return Attempt(int(t_ns[start]), int(t_ns[k]), 0.0, trades + 1, "wiped")
            k += 1
        if k >= n:
            return Attempt(
                int(t_ns[start]),
                int(t_ns[-1]),
                equity + side * (exit_px[-1] - entry) * oz,
                trades + 1,
                "end_of_data",
            )
        equity += side * (exit_px[k] - entry) * oz
        trades += 1
        if equity >= rule.goal_usd:
            return Attempt(int(t_ns[start]), int(t_ns[k]), equity, trades, "goal")
        i = k + 1
    return Attempt(int(t_ns[start]), int(t_ns[-1]), equity, trades, "end_of_data")


def hourly_starts(t_ns: np.ndarray) -> list[int]:
    """Index of the first tick of every clock hour that has quotes."""
    hours = t_ns // (3600 * SEC)
    return [int(k) for k in np.flatnonzero(np.r_[True, hours[1:] != hours[:-1]])]
