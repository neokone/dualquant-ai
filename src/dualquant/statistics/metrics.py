"""Performance metrics with explicit conventions (spec §11.4, §1.1).

Conventions:
- returns are simple per-bar returns of mark-to-market equity;
- Sharpe/Sortino use a zero risk-free rate and are annualised with sqrt(periods_per_year),
  where ``periods_per_year`` is passed explicitly (e.g. 525_600 for 24/7 1-minute bars);
  no autocorrelation correction is applied, which is stated in every report;
- an undefined metric is ``None`` with a reason in ``undefined``, never a fabricated 0;
- USD/second is reported per calendar second and per exposed second, with its period.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal

import numpy as np

MIN_TRADES_FOR_STATS = 30


@dataclass(frozen=True, slots=True)
class Metrics:
    period_start_ns: int
    period_end_ns: int
    starting_equity: float
    final_equity: float
    net_pnl: float
    total_return: float
    max_drawdown: float
    max_drawdown_duration_s: float
    sharpe: float | None
    sortino: float | None
    volatility_per_period: float | None
    trades: int
    win_rate: float | None
    avg_win: float | None
    avg_loss: float | None
    profit_factor: float | None
    expectancy_per_trade: float | None
    exposure_fraction: float | None
    cvar_95_per_period: float | None
    usd_per_calendar_second: float | None
    usd_per_exposed_second: float | None
    conventions: str
    undefined: dict[str, str] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()


def _drawdown(ts: np.ndarray, eq: np.ndarray) -> tuple[float, int]:
    """Max relative drawdown and the longest peak-to-recovery time in ns (to the end if unrecovered)."""
    peak = np.maximum.accumulate(eq)
    longest, start = 0, None
    for i in range(len(eq)):
        if eq[i] < peak[i]:
            start = ts[i - 1] if start is None else start
            longest = max(longest, int(ts[i] - start))
        elif start is not None:
            longest = max(longest, int(ts[i] - start))
            start = None
    return float(((peak - eq) / peak).max()), longest


def _risk_ratios(
    rets: np.ndarray, periods_per_year: float, undefined: dict[str, str]
) -> tuple[float | None, float | None, float | None, float | None]:
    sd = float(rets.std(ddof=1)) if len(rets) > 1 else 0.0
    ann = math.sqrt(periods_per_year)
    sharpe = vol = sortino = cvar = None
    if sd > 0:
        vol = sd
        sharpe = float(rets.mean() / sd * ann)
    else:
        undefined["sharpe"] = "zero or undefined return volatility"
    if int((rets < 0).sum()) > 1:
        sortino = float(rets.mean() / np.sqrt(np.mean(np.minimum(rets, 0.0) ** 2)) * ann)
    else:
        undefined["sortino"] = "fewer than two negative periods"
    if len(rets) >= 20:
        cvar = float(np.sort(rets)[: max(1, int(len(rets) * 0.05))].mean())
    else:
        undefined["cvar_95"] = "fewer than 20 periods"
    return sharpe, sortino, vol, cvar


def compute_metrics(
    equity_curve: Sequence[tuple[int, Decimal]],
    trade_pnls: Sequence[Decimal],
    exposed_seconds: float,
    periods_per_year: float,
) -> Metrics:
    if len(equity_curve) < 2:
        raise ValueError("at least two equity points are required")
    ts = np.array([t for t, _ in equity_curve], dtype=np.int64)
    eq = np.array([float(v) for _, v in equity_curve], dtype=float)
    if np.any(np.diff(ts) <= 0):
        raise ValueError("equity curve timestamps must be strictly increasing")
    if not np.all(np.isfinite(eq)) or eq[0] <= 0:
        raise ValueError("equity must be finite and start positive")
    undefined: dict[str, str] = {}
    warnings: list[str] = []

    rets = np.diff(eq) / eq[:-1]
    max_dd, longest = _drawdown(ts, eq)
    sharpe, sortino, vol, cvar = _risk_ratios(rets, periods_per_year, undefined)

    pnl = np.array([float(p) for p in trade_pnls], dtype=float)
    wins, losses = pnl[pnl > 0], pnl[pnl < 0]
    n = len(pnl)
    win_rate = float(len(wins) / n) if n else None
    avg_win = float(wins.mean()) if len(wins) else None
    avg_loss = float(losses.mean()) if len(losses) else None
    pf = float(wins.sum() / -losses.sum()) if len(losses) else None
    if n == 0:
        undefined["trades"] = "no closed trade"
    if not len(losses):
        undefined["profit_factor"] = "no losing trade"
    if 0 < n < MIN_TRADES_FOR_STATS:
        warnings.append(f"SMALL_SAMPLE: {n} trades < {MIN_TRADES_FOR_STATS}")

    seconds = (ts[-1] - ts[0]) / 1e9
    net = float(eq[-1] - eq[0])
    per_exposed = net / exposed_seconds if exposed_seconds > 0 else None
    if per_exposed is None:
        undefined["usd_per_exposed_second"] = "never exposed"
    return Metrics(
        period_start_ns=int(ts[0]),
        period_end_ns=int(ts[-1]),
        starting_equity=float(eq[0]),
        final_equity=float(eq[-1]),
        net_pnl=net,
        total_return=net / float(eq[0]),
        max_drawdown=max_dd,
        max_drawdown_duration_s=longest / 1e9,
        sharpe=sharpe,
        sortino=sortino,
        volatility_per_period=vol,
        trades=n,
        win_rate=win_rate,
        avg_win=avg_win,
        avg_loss=avg_loss,
        profit_factor=pf,
        expectancy_per_trade=float(pnl.mean()) if n else None,
        exposure_fraction=min(1.0, exposed_seconds / seconds) if seconds > 0 else None,
        cvar_95_per_period=cvar,
        usd_per_calendar_second=net / seconds if seconds > 0 else None,
        usd_per_exposed_second=per_exposed,
        conventions=(
            f"simple per-bar returns; rf=0; annualised sqrt({periods_per_year:g}); "
            "no autocorrelation correction; simulated historical result"
        ),
        undefined=undefined,
        warnings=tuple(warnings),
    )
