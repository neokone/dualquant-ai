"""Tick-level microstructure research on Tardis quotes and trades (H-OFI_TAKER, H-XVENUE_ARB).

Everything here is causal: a signal at time t only uses quotes with a timestamp <= t, and an
order sent at t fills at the opposite best quote in force at t + latency (the price a taker
order would have met), never at the mid. Costs are taker fees per side; no rebate is assumed.

Timestamps are microseconds. ``timestamp`` is the venue's own clock; ``local_timestamp`` is when
the Tardis recorder (GCP Tokyo for MEXC, OKX and Bitget, all three matching in AWS Tokyo)
received the message, which is what one observer in Tokyo sees. Single-venue studies use the
venue clock; cross-venue studies use the receipt clock, so no venue gets a clock advantage.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

US = 1_000_000


@dataclass(frozen=True, slots=True)
class Quotes:
    """Best bid and ask, strictly increasing time, crossed or empty books removed."""

    t: np.ndarray  # int64 µs
    bid: np.ndarray
    ask: np.ndarray
    bq: np.ndarray
    aq: np.ndarray
    dropped: int  # rows removed (crossed, zero, duplicate timestamps)

    @property
    def mid(self) -> np.ndarray:
        return np.asarray((self.bid + self.ask) / 2, dtype=float)


def load_quotes(path: Path, clock: str = "timestamp") -> Quotes:
    if clock not in ("timestamp", "local_timestamp"):
        raise ValueError("clock must be timestamp or local_timestamp")
    df = pd.read_csv(
        path, usecols=[clock, "bid_price", "bid_amount", "ask_price", "ask_amount"], dtype="float64"
    )
    n0 = len(df)
    df = df.dropna()
    df = df[(df.bid_price > 0) & (df.ask_price > df.bid_price) & (df.bid_amount > 0) & (df.ask_amount > 0)]
    df = df.sort_values(clock, kind="stable")
    df = df.drop_duplicates(clock, keep="last")  # the last state at a timestamp is the one in force
    return Quotes(
        df[clock].to_numpy("int64"),
        df.bid_price.to_numpy(),
        df.ask_price.to_numpy(),
        df.bid_amount.to_numpy(),
        df.ask_amount.to_numpy(),
        n0 - len(df),
    )


def ofi_events(q: Quotes) -> np.ndarray:
    """Order flow imbalance of each quote update (Cont, Kukanov, Stoikov 2014, eq. 2)."""
    e = np.zeros(len(q.t))
    pb, pa = q.bid[1:], q.ask[1:]
    pb0, pa0 = q.bid[:-1], q.ask[:-1]
    e[1:] = (
        q.bq[1:] * (pb >= pb0) - q.bq[:-1] * (pb <= pb0) - q.aq[1:] * (pa <= pa0) + q.aq[:-1] * (pa >= pa0)
    )
    return e


def micro_price(q: Quotes) -> np.ndarray:
    """Size-weighted mid (bid * ask size + ask * bid size) / total size at the best quotes."""
    return np.asarray((q.bid * q.aq + q.ask * q.bq) / (q.bq + q.aq), dtype=float)


def book_imbalance_top(q: Quotes) -> np.ndarray:
    """(bid size - ask size) / (bid size + ask size) at the best quotes, in [-1, 1]."""
    return np.asarray((q.bq - q.aq) / (q.bq + q.aq), dtype=float)


def vpin(
    trade_t: np.ndarray, size: np.ndarray, buy: np.ndarray, bucket_volume: float, window: int = 50
) -> tuple[np.ndarray, np.ndarray]:
    """VPIN of Easley, Lopez de Prado and O'Hara (2012) on trades with a known aggressor side.

    Trades fill equal-volume buckets in time order (a trade that overflows a bucket is split);
    VPIN at the close of bucket n is sum |V_sell - V_buy| / (window * bucket_volume) over the last
    ``window`` buckets. Returns (bucket close times, VPIN), the first ``window - 1`` buckets omitted.
    """
    if bucket_volume <= 0 or window < 1:
        raise ValueError("bucket_volume and window must be positive")
    closes: list[int] = []
    imb: list[float] = []
    filled = signed = 0.0
    for t, vol, b in zip(trade_t, size, buy, strict=True):
        left = float(vol)
        while left > 0:
            take = min(left, bucket_volume - filled)
            filled += take
            signed += take if b else -take
            left -= take
            if filled >= bucket_volume - 1e-12:
                closes.append(int(t))
                imb.append(abs(signed))
                filled = signed = 0.0
    if len(imb) < window:
        return np.empty(0, dtype="int64"), np.empty(0)
    c = np.cumsum(np.r_[0.0, imb])
    return np.asarray(closes[window - 1 :], dtype="int64"), (c[window:] - c[:-window]) / (
        window * bucket_volume
    )


def state_at(q: Quotes, times: np.ndarray) -> np.ndarray:
    """Index of the quote in force at each time (last update <= time); -1 before the first."""
    return np.searchsorted(q.t, times, side="right") - 1


@dataclass(frozen=True, slots=True)
class Grid:
    """Fixed intervals ending at ``end``; OFI summed within, quotes taken at each end."""

    end: np.ndarray  # µs
    ofi: np.ndarray  # normalised by the trailing mean top-of-book depth (causal)
    mid: np.ndarray
    spread_bps: np.ndarray


def grid(q: Quotes, interval_s: float, depth_window: int = 300) -> Grid:
    step = int(interval_s * US)
    start = (q.t[0] // step + 1) * step
    ends = np.arange(start, q.t[-1], step, dtype="int64")
    e = ofi_events(q)
    cum = np.concatenate([[0.0], np.cumsum(e)])
    idx = state_at(q, ends)
    ofi = np.diff(cum[idx + 1], prepend=cum[idx[0] + 1])
    depth = (q.bq[idx] + q.aq[idx]) / 2
    # trailing mean of past depth only: day-level normalisation would look ahead
    trailing = (
        pd.Series(depth).rolling(depth_window, min_periods=min(10, depth_window)).mean().shift(1).to_numpy()
    )
    mid = q.mid[idx]
    return Grid(ends, ofi / trailing, mid, (q.ask[idx] - q.bid[idx]) / mid * 1e4)


def ols(x: np.ndarray, y: np.ndarray) -> tuple[float, float, float]:
    """(intercept, slope, R²) on finite pairs."""
    m = np.isfinite(x) & np.isfinite(y)
    x, y = x[m], y[m]
    if len(x) < 10 or np.var(x) == 0:
        return 0.0, 0.0, 0.0
    slope, intercept = np.polyfit(x, y, 1)
    resid = y - (intercept + slope * x)
    return float(intercept), float(slope), float(1 - resid.var() / y.var())


def oos_r2(x: np.ndarray, y: np.ndarray, intercept: float, slope: float) -> float:
    """Out-of-sample R² of a frozen fit against the zero forecast (a martingale mid)."""
    m = np.isfinite(x) & np.isfinite(y)
    pred = intercept + slope * x[m]
    sse, sst = np.sum((y[m] - pred) ** 2), np.sum(y[m] ** 2)
    return float(1 - sse / sst) if sst > 0 else 0.0


def returns_bps(g: Grid) -> tuple[np.ndarray, np.ndarray]:
    """(contemporaneous, next-interval) mid returns in basis points."""
    r = np.diff(np.log(g.mid), prepend=np.nan) * 1e4
    return r, np.append(r[1:], np.nan)


@dataclass(frozen=True, slots=True)
class TakerResult:
    trades: int
    gross_bps: float  # mean per trade, before fees
    net_bps: float  # mean per trade, after fees
    net_total_bps: float
    hit_rate: float


def taker_backtest(
    q: Quotes,
    signal_times: np.ndarray,
    direction: np.ndarray,
    *,
    horizon_s: float,
    latency_ms: float,
    fee_bps: float,
) -> TakerResult:
    """Market order at the opposite best quote in force ``latency`` after each signal, exit by a
    market order ``horizon`` later; one position at a time (signals during a trade are skipped)."""
    lat, hold = int(latency_ms * 1000), int(horizon_s * US)
    i_in = state_at(q, signal_times + lat)
    i_out = state_at(q, signal_times + lat + hold)
    pnl: list[float] = []
    busy_until = -1
    last = q.t[-1]
    for t, d, a, b in zip(signal_times, direction, i_in, i_out, strict=True):
        if d == 0 or t < busy_until or a < 0 or t + lat + hold > last:
            continue
        entry = q.ask[a] if d > 0 else q.bid[a]
        exit_ = q.bid[b] if d > 0 else q.ask[b]
        pnl.append(d * (exit_ / entry - 1) * 1e4)
        busy_until = t + lat + hold
    if not pnl:
        return TakerResult(0, 0.0, 0.0, 0.0, 0.0)
    gross = np.array(pnl)
    net = gross - 2 * fee_bps
    return TakerResult(
        len(gross), float(gross.mean()), float(net.mean()), float(net.sum()), float((net > 0).mean())
    )


def mids_on_clock(q: Quotes, ends: np.ndarray) -> np.ndarray:
    idx = state_at(q, ends)
    out = np.asarray(q.mid[np.clip(idx, 0, None)], dtype=float)
    out[idx < 0] = np.nan
    return out


def lead_lag(a: np.ndarray, b: np.ndarray, max_lag: int) -> dict[int, float]:
    """corr(a_t, b_{t-k}) for k in [-max_lag, max_lag]: k > 0 means b leads a."""
    out = {}
    for k in range(-max_lag, max_lag + 1):
        if k >= 0:
            x, y = a[k:], b[: len(b) - k]
        else:
            x, y = a[: len(a) + k], b[-k:]
        m = np.isfinite(x) & np.isfinite(y)
        out[k] = float(np.corrcoef(x[m], y[m])[0, 1]) if m.sum() > 10 else float("nan")
    return out
