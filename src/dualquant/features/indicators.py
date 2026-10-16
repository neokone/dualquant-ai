"""Causal, incremental indicators.

Each indicator is updated with one *closed* bar at a time and exposes ``value`` computed from
that bar and earlier ones only; ``None`` means "not enough history" (never a fabricated 0).
Vectorised reference versions (``*_series``) exist for tests: the online and batch results
must match bar for bar, which also proves the online versions cannot peek ahead.
"""

from __future__ import annotations

import math
from collections import deque

import numpy as np
import pandas as pd


class EMA:
    def __init__(self, period: int) -> None:
        if period < 1:
            raise ValueError("period must be >= 1")
        self.period = period
        self._alpha = 2.0 / (period + 1)
        self._count = 0
        self._value: float | None = None

    def update(self, x: float) -> None:
        if not math.isfinite(x):
            raise ValueError("non-finite input")
        self._value = x if self._value is None else self._value + self._alpha * (x - self._value)
        self._count += 1

    @property
    def value(self) -> float | None:
        return self._value if self._count >= self.period else None


class ATR:
    """Wilder's average true range."""

    def __init__(self, period: int) -> None:
        if period < 1:
            raise ValueError("period must be >= 1")
        self.period = period
        self._prev_close: float | None = None
        self._trs: list[float] = []
        self._value: float | None = None

    def update(self, high: float, low: float, close: float) -> None:
        if not all(math.isfinite(v) for v in (high, low, close)) or high < low:
            raise ValueError("invalid bar")
        tr = (
            high - low
            if self._prev_close is None
            else max(high - low, abs(high - self._prev_close), abs(low - self._prev_close))
        )
        self._prev_close = close
        if self._value is None:
            self._trs.append(tr)
            if len(self._trs) == self.period:
                self._value = sum(self._trs) / self.period
        else:
            self._value = (self._value * (self.period - 1) + tr) / self.period

    @property
    def value(self) -> float | None:
        return self._value


class Channel:
    """Highest high / lowest low of the previous ``period`` bars, excluding the current bar."""

    def __init__(self, period: int) -> None:
        if period < 1:
            raise ValueError("period must be >= 1")
        self.period = period
        self._highs: deque[float] = deque(maxlen=period)
        self._lows: deque[float] = deque(maxlen=period)
        self.upper: float | None = None
        self.lower: float | None = None

    def update(self, high: float, low: float) -> None:
        # publish the channel of the bars *before* this one, then include this bar
        if len(self._highs) == self.period:
            self.upper, self.lower = max(self._highs), min(self._lows)
        self._highs.append(high)
        self._lows.append(low)


class ZScore:
    def __init__(self, period: int) -> None:
        if period < 2:
            raise ValueError("period must be >= 2")
        self.period = period
        self._xs: deque[float] = deque(maxlen=period)

    def update(self, x: float) -> None:
        if not math.isfinite(x):
            raise ValueError("non-finite input")
        self._xs.append(x)

    @property
    def value(self) -> float | None:
        if len(self._xs) < self.period:
            return None
        arr = np.fromiter(self._xs, dtype=float)
        sd = float(arr.std(ddof=1))
        return None if sd == 0.0 else float((arr[-1] - arr.mean()) / sd)


# -- vectorised references (tests) -------------------------------------------------------------
def ema_series(x: pd.Series, period: int) -> pd.Series:
    out = x.ewm(alpha=2.0 / (period + 1), adjust=False).mean()
    out.iloc[: period - 1] = np.nan
    return out


def channel_series(high: pd.Series, low: pd.Series, period: int) -> tuple[pd.Series, pd.Series]:
    return high.rolling(period).max().shift(1), low.rolling(period).min().shift(1)


def zscore_series(x: pd.Series, period: int) -> pd.Series:
    # exact per-window computation: pandas' rolling std accumulates rounding error
    values = x.to_numpy(dtype=float)
    out = np.full(len(values), np.nan)
    if len(values) >= period:
        windows = np.lib.stride_tricks.sliding_window_view(values, period)
        sd = windows.std(axis=1, ddof=1)
        z = (windows[:, -1] - windows.mean(axis=1)) / np.where(sd == 0.0, np.nan, sd)
        out[period - 1 :] = z
    return pd.Series(out, index=x.index)
