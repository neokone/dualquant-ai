"""Transparent, past-only regime rules with hysteresis and a confirmation delay (spec §11.1, §12.3).

Two axes are classified on each *closed* bar:
- trend: ``|EMA_fast - EMA_slow| / ATR`` above ``trend_enter`` enters TREND, below ``trend_exit``
  returns to RANGE, in between keeps the previous state (hysteresis);
- volatility: realised volatility of the last ``vol_window`` log returns compared with the
  quantiles of its own *previous* ``vol_lookback`` values (the current value is excluded), again
  with an enter/exit band.
A new label is published only after it has been the raw label for ``confirm_bars`` consecutive
bars, which bounds switches caused by noise. ``None`` means "not enough history".
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import asdict, dataclass

import numpy as np

from dualquant.features.indicators import ATR, EMA
from dualquant.strategies.signals import BarView

TREND_STATES = frozenset({"TREND_LOW_VOL", "TREND_HIGH_VOL"})
LOW_VOL_STATES = frozenset({"TREND_LOW_VOL", "RANGE_LOW_VOL"})


@dataclass(frozen=True, slots=True)
class RuleRegimeParams:
    fast: int = 20
    slow: int = 100
    atr_period: int = 14
    trend_enter: float = 1.0
    trend_exit: float = 0.5
    vol_window: int = 60
    vol_lookback: int = 500
    vol_enter_q: float = 0.7
    vol_exit_q: float = 0.5
    confirm_bars: int = 5

    def __post_init__(self) -> None:
        if not 1 <= self.fast < self.slow:
            raise ValueError("require 1 <= fast < slow")
        if not 0 < self.trend_exit <= self.trend_enter:
            raise ValueError("require 0 < trend_exit <= trend_enter")
        if not 0 < self.vol_exit_q <= self.vol_enter_q < 1:
            raise ValueError("require 0 < vol_exit_q <= vol_enter_q < 1")
        if self.vol_window < 2 or self.vol_lookback < 10 or self.confirm_bars < 1 or self.atr_period < 1:
            raise ValueError("vol_window >= 2, vol_lookback >= 10, confirm_bars >= 1, atr_period >= 1")


class RuleRegimeClassifier:
    name = "rule_regime"

    def __init__(self, params: RuleRegimeParams | None = None) -> None:
        self.p = params or RuleRegimeParams()
        self._fast, self._slow, self._atr = EMA(self.p.fast), EMA(self.p.slow), ATR(self.p.atr_period)
        self._rets: deque[float] = deque(maxlen=self.p.vol_window)
        self._vol_hist: deque[float] = deque(maxlen=self.p.vol_lookback)
        self._prev_close: float | None = None
        self._trend: bool | None = None
        self._high_vol: bool | None = None
        self._label: str | None = None
        self._candidate: str | None = None
        self._streak = 0

    def params(self) -> dict[str, float | int | bool]:
        return {f"regime_{k}": v for k, v in asdict(self.p).items()}

    def _vol(self) -> float | None:
        if len(self._rets) < self.p.vol_window:
            return None
        return float(np.fromiter(self._rets, dtype=float).std(ddof=1))

    def _raw(self, close: float) -> str | None:
        f, s, atr = self._fast.value, self._slow.value, self._atr.value
        vol = self._vol()
        if f is None or s is None or atr is None or vol is None:
            if vol is not None:
                self._vol_hist.append(vol)
            return None
        strength = abs(f - s) / atr if atr > 0 else 0.0
        if self._trend is None:
            self._trend = strength >= self.p.trend_enter
        elif self._trend and strength < self.p.trend_exit:
            self._trend = False
        elif not self._trend and strength >= self.p.trend_enter:
            self._trend = True
        ready = len(self._vol_hist) == self.p.vol_lookback
        if ready:
            hist = np.fromiter(self._vol_hist, dtype=float)
            hi, lo = np.quantile(hist, self.p.vol_enter_q), np.quantile(hist, self.p.vol_exit_q)
            if self._high_vol is None:
                self._high_vol = vol > hi
            elif self._high_vol and vol < lo:
                self._high_vol = False
            elif not self._high_vol and vol > hi:
                self._high_vol = True
        self._vol_hist.append(vol)  # appended after use: the threshold never includes the present
        if not ready:
            return None
        return f"{'TREND' if self._trend else 'RANGE'}_{'HIGH' if self._high_vol else 'LOW'}_VOL"

    def update(self, bar: BarView) -> str | None:
        if not all(math.isfinite(v) for v in (bar.high, bar.low, bar.close)) or bar.close <= 0:
            raise ValueError("invalid bar")
        if self._prev_close is not None:
            self._rets.append(math.log(bar.close / self._prev_close))
        self._prev_close = bar.close
        self._fast.update(bar.close)
        self._slow.update(bar.close)
        self._atr.update(bar.high, bar.low, bar.close)
        raw = self._raw(bar.close)
        if raw is None:
            return self._label
        if self._label is None:
            self._label, self._candidate, self._streak = raw, raw, self.p.confirm_bars
            return self._label
        if raw == self._label:
            self._candidate, self._streak = None, 0
        elif raw == self._candidate:
            self._streak += 1
        else:
            self._candidate, self._streak = raw, 1
        if self._candidate is not None and self._streak >= self.p.confirm_bars:
            self._label, self._candidate, self._streak = self._candidate, None, 0
        return self._label
