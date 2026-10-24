"""Weekly cross-sectional crypto momentum portfolio simulation (research/hypotheses/H-XSMOM_WEEKLY.yaml).

A vectorised-by-asset, hour-by-hour simulation of a portfolio that trades only at weekly
rebalances. Causality:

- the signal at a rebalance ``t`` (Monday 00:00 UTC) uses closes of bars that *closed* by ``t``:
  the bar opened at ``t - 1 h`` and the bar opened 28 days before it (an earlier bar within
  ``max_staleness`` stands in for a missing one);
- execution is at the open of the bar opened at ``t``; an asset without that bar cannot trade and
  keeps its position until the next rebalance (counted as ``deferred``);
- funding settles every 8 h on the position held at the settlement instant, marked at the last
  known price; trades at the same instant come after it.

Capital is fixed (no reinvestment): targets are fractions of ``capital`` at every rebalance.
Costs per side: (fee + extra slippage) per USD traded + half the spread per unit traded. Funding
before ``observed_from`` is an assumed adverse rate paid by every position, long or short; after,
the observed rate (longs pay a positive rate, shorts receive it), payments multiplied by the
scenario and receipts not.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

HOUR = pd.Timedelta(hours=1)


@dataclass(frozen=True, slots=True)
class Costs:
    fee: float  # per side, per USD traded
    half_spread: Mapping[str, float]  # per asset, in price units (half the quoted spread)
    extra_slippage: float  # per side, per USD traded
    funding_mult: float
    adverse_rate: float  # per 8 h, before observations


@dataclass(slots=True)
class SimResult:
    daily: pd.Series  # net USD per UTC day
    fees: float = 0.0
    funding: float = 0.0
    turnover_usd: float = 0.0
    trades: int = 0
    deferred: int = 0
    rebalances: int = 0
    exposure: list[float] = field(default_factory=list)  # gross notional / capital after each rebalance

    @property
    def net(self) -> float:
        return float(self.daily.sum())


def mondays(start: pd.Timestamp, end: pd.Timestamp) -> list[pd.Timestamp]:
    """Monday 00:00 UTC instants in [start, end)."""
    first = start.normalize() + pd.Timedelta(days=(7 - start.weekday()) % 7)
    if first < start:
        first += pd.Timedelta(days=7)
    return list(pd.date_range(first, end - pd.Timedelta(microseconds=1), freq="7D", tz="UTC"))


def _close_asof(closes: pd.Series, at: pd.Timestamp, max_staleness: pd.Timedelta) -> float | None:
    """Close of the bar opened at ``at`` or the last earlier one within ``max_staleness``."""
    part = closes.loc[at - max_staleness : at].dropna()
    return float(part.iloc[-1]) if len(part) else None


def momentum(
    closes: pd.DataFrame, t: pd.Timestamp, lookback: pd.Timedelta, max_staleness: pd.Timedelta
) -> dict[str, float]:
    """28-day return per asset known at ``t`` (bars opened at t-1h and t-1h-lookback)."""
    out: dict[str, float] = {}
    for asset in closes.columns:
        now = _close_asof(closes[asset], t - HOUR, max_staleness)
        then = _close_asof(closes[asset], t - HOUR - lookback, max_staleness)
        if now is not None and then is not None and then > 0:
            out[asset] = now / then - 1.0
    return out


def rank_targets(scores: Mapping[str, float], top_k: int, *, allow_short: bool) -> dict[str, float]:
    """Fractions of capital: top-k long (and bottom-k short) at 1/(2k) each; long-only 1/k if positive."""
    ranked = sorted(scores, key=lambda a: (-scores[a], a))  # ties broken by name: deterministic
    if allow_short:
        if len(ranked) < 2 * top_k:
            return {}
        w = 1.0 / (2 * top_k)
        return {**{a: w for a in ranked[:top_k]}, **{a: -w for a in ranked[-top_k:]}}
    if len(ranked) < top_k:
        return {}
    return {a: 1.0 / top_k for a in ranked[:top_k] if scores[a] > 0}


def equal_weight_targets(scores: Mapping[str, float]) -> dict[str, float]:
    return {a: 1.0 / len(scores) for a in scores} if scores else {}


def simulate(  # noqa: PLR0912, PLR0915 (one hourly loop carrying every cash flow)
    opens: pd.DataFrame,
    closes: pd.DataFrame,
    targets_at: Callable[[pd.Timestamp], dict[str, float]],
    *,
    start: pd.Timestamp,
    end: pd.Timestamp,
    capital: float,
    costs: Costs,
    funding: Mapping[str, pd.Series],
    observed_from: pd.Timestamp,
) -> SimResult:
    """Simulate [start, end); positions are flat at ``start`` and marked (not closed) at ``end``."""
    if not opens.index.equals(closes.index) or list(opens.columns) != list(closes.columns):
        raise ValueError("opens and closes must share index and columns")
    assets = list(opens.columns)
    index = opens.index[(opens.index >= start) & (opens.index < end)]
    reb = set(mondays(start, end))
    qty = dict.fromkeys(assets, 0.0)
    mark: dict[str, float | None] = dict.fromkeys(assets, None)
    # last known close before start, so the first open after start does not book a gap
    for a in assets:
        mark[a] = _close_asof(closes[a], start - HOUR, pd.Timedelta(days=3650))
    pnl: dict[pd.Timestamp, float] = {}
    res = SimResult(daily=pd.Series(dtype=float))
    o_np, c_np = opens.loc[index].to_numpy(), closes.loc[index].to_numpy()
    for i, t in enumerate(index):
        day = t.normalize()
        cash = 0.0
        # 1. gap from the last mark to this bar's open, with the position held before t
        for j, a in enumerate(assets):
            o = o_np[i, j]
            if not math.isnan(o):
                m = mark[a]
                if m is not None and qty[a]:
                    cash += qty[a] * (o - m)
                mark[a] = o
        # 2. funding at 00/08/16 UTC on the position held at that instant
        if t.hour % 8 == 0 and t.minute == 0:
            for a in assets:
                m = mark[a]
                if not qty[a] or m is None:
                    continue
                notional = qty[a] * m
                if t < observed_from:
                    flow = -abs(notional) * costs.adverse_rate * costs.funding_mult
                else:
                    series = funding.get(a)
                    if series is None or t not in series.index:
                        raise ValueError(f"no observed funding for {a} at {t}")
                    flow = -notional * float(series.loc[t])
                    if flow < 0:
                        flow *= costs.funding_mult
                cash += flow
                res.funding += flow
        # 3. weekly rebalance at the open
        if t in reb:
            res.rebalances += 1
            tgt = targets_at(t)
            for j, a in enumerate(assets):
                want = tgt.get(a, 0.0) * capital
                o = o_np[i, j]
                if math.isnan(o):
                    if abs(want - qty[a] * (mark[a] or 0.0)) > 1e-9:
                        res.deferred += 1
                    continue
                new_q = want / o
                traded = abs(new_q - qty[a]) * o
                if traded > 1e-9:
                    cost = (
                        traded * (costs.fee + costs.extra_slippage)
                        + abs(new_q - qty[a]) * costs.half_spread[a]
                    )
                    cash -= cost
                    res.fees += cost
                    res.turnover_usd += traded
                    res.trades += 1
                    qty[a] = new_q
            res.exposure.append(sum(abs(qty[a] * (mark[a] or 0.0)) for a in assets) / capital)
        # 4. open -> close of this bar with the position after any trade
        for j, a in enumerate(assets):
            c = c_np[i, j]
            if not math.isnan(c):
                m = mark[a]
                if m is not None and qty[a]:
                    cash += qty[a] * (c - m)
                mark[a] = c
        pnl[day] = pnl.get(day, 0.0) + cash
    days = pd.date_range(start.normalize(), (end - HOUR).normalize(), freq="D", tz="UTC")
    res.daily = pd.Series(pnl, dtype=float).reindex(days, fill_value=0.0)
    return res


def max_drawdown(daily: pd.Series) -> float:
    curve = daily.cumsum().to_numpy()
    peak = np.maximum.accumulate(np.concatenate([[0.0], curve]))[1:]
    return float((peak - curve).max()) if len(curve) else 0.0
