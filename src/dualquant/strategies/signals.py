"""Signal models: pure, causal state machines fed with one closed bar at a time (spec §12.2).

``update`` returns the *target* position direction (-1, 0, +1) or ``None`` while warming up.
Signals never see the account, the risk limits or future bars; sizing and risk live elsewhere.
"""

from __future__ import annotations

import itertools
import math
from collections import deque
from dataclasses import dataclass
from typing import Protocol

from dualquant.features.indicators import EMA, Channel, ZScore

NS_PER_HOUR = 3_600_000_000_000


@dataclass(frozen=True, slots=True)
class BarView:
    open: float
    high: float
    low: float
    close: float
    ts_ns: int = 0  # bar *close* time (UTC ns); 0 when the caller has no clock (price-only models)


def _close_hour(bar: BarView) -> int:
    if bar.ts_ns <= 0:
        raise ValueError("this signal needs the bar close time (BarView.ts_ns)")
    return (bar.ts_ns // NS_PER_HOUR) % 24


class SignalModel(Protocol):
    name: str
    family: str

    def params(self) -> dict[str, float | int | bool]: ...
    def update(self, bar: BarView) -> int | None: ...


class RegimeClassifier(Protocol):
    name: str

    def params(self) -> dict[str, float | int | bool]: ...
    def update(self, bar: BarView) -> str | None: ...


class FlatBaseline:
    """Null model: never exposed. Any candidate must beat doing nothing after costs."""

    name = "flat"
    family = "BASELINE"

    def params(self) -> dict[str, float | int | bool]:
        return {}

    def update(self, bar: BarView) -> int | None:
        return 0


class BuyAndHold:
    """Passive reference: long from the first bar to the end."""

    name = "buy_and_hold"
    family = "BASELINE"

    def params(self) -> dict[str, float | int | bool]:
        return {}

    def update(self, bar: BarView) -> int | None:
        return 1


class TrendMomentum:
    name = "trend_ema"
    family = "TREND_MOMENTUM"

    def __init__(self, fast: int, slow: int, allow_short: bool = True) -> None:
        if not 1 <= fast < slow:
            raise ValueError("require 1 <= fast < slow")
        self.fast, self.slow, self.allow_short = EMA(fast), EMA(slow), allow_short

    def params(self) -> dict[str, float | int | bool]:
        return {"fast": self.fast.period, "slow": self.slow.period, "allow_short": self.allow_short}

    def update(self, bar: BarView) -> int | None:
        self.fast.update(bar.close)
        self.slow.update(bar.close)
        f, s = self.fast.value, self.slow.value
        if f is None or s is None:
            return None
        if f > s:
            return 1
        if f < s:
            return -1 if self.allow_short else 0
        return 0


class RangeBreakout:
    """Donchian breakout: enter beyond the ``entry`` channel, exit through the ``exit`` channel."""

    name = "range_breakout"
    family = "RANGE_BREAKOUT"

    def __init__(self, entry: int, exit_: int, allow_short: bool = True) -> None:
        if not 1 <= exit_ <= entry:
            raise ValueError("require 1 <= exit <= entry")
        self.entry, self.exit, self.allow_short = Channel(entry), Channel(exit_), allow_short
        self._state = 0

    def params(self) -> dict[str, float | int | bool]:
        return {"entry": self.entry.period, "exit": self.exit.period, "allow_short": self.allow_short}

    def update(self, bar: BarView) -> int | None:
        self.entry.update(bar.high, bar.low)
        self.exit.update(bar.high, bar.low)
        if self.entry.upper is None or self.entry.lower is None:
            return None
        assert self.exit.upper is not None and self.exit.lower is not None
        if self._state == 1 and bar.close < self.exit.lower:
            self._state = 0
        elif self._state == -1 and bar.close > self.exit.upper:
            self._state = 0
        if bar.close > self.entry.upper:
            self._state = 1
        elif bar.close < self.entry.lower and self.allow_short:
            self._state = -1
        return self._state


class MeanReversion:
    """Fade z-score extremes; exit near the mean. Kept as a research axis, not a default."""

    name = "mean_reversion_z"
    family = "MEAN_REVERSION"

    def __init__(self, period: int, entry_z: float, exit_z: float) -> None:
        if not 0 <= exit_z < entry_z:
            raise ValueError("require 0 <= exit_z < entry_z")
        self.z, self.entry_z, self.exit_z = ZScore(period), entry_z, exit_z
        self._state = 0

    def params(self) -> dict[str, float | int | bool]:
        return {"period": self.z.period, "entry_z": self.entry_z, "exit_z": self.exit_z}

    def update(self, bar: BarView) -> int | None:
        self.z.update(bar.close)
        z = self.z.value
        if z is None:
            return None if self._state == 0 else self._state
        if self._state != 0 and abs(z) <= self.exit_z:
            self._state = 0
        if z >= self.entry_z:
            self._state = -1
        elif z <= -self.entry_z:
            self._state = 1
        return self._state


class RegimeGated:
    """Ablation wrapper: the inner signal trades only while the causal regime is ``allowed``.

    Both models are updated on every bar so their state never depends on the gate. Outside the
    allowed regimes the target is flat; while the regime is unknown the target is ``None``.
    """

    family = "REGIME_GATED"

    def __init__(self, inner: SignalModel, classifier: RegimeClassifier, allowed: frozenset[str]) -> None:
        if not allowed:
            raise ValueError("allowed regimes must not be empty")
        self.inner, self.classifier, self.allowed = inner, classifier, allowed
        self.name = f"{inner.name}+{classifier.name}"

    def params(self) -> dict[str, float | int | bool]:
        out = dict(self.inner.params())
        out.update(self.classifier.params())
        out.update({f"allow_{s}": True for s in sorted(self.allowed)})
        return out

    def update(self, bar: BarView) -> int | None:
        target = self.inner.update(bar)
        regime = self.classifier.update(bar)
        if target is None or regime is None:
            return None
        return target if regime in self.allowed else 0


class TimeSeriesMomentum:
    """Sign of the trailing ``lookback``-bar return, rebalanced once a day at ``rebalance_hour``.

    Sources: Moskowitz, Ooi and Pedersen (2012), Liu and Tsyvinski (2021). Between rebalances the
    target is held, so the signal changes at most once a day.
    """

    name = "tsmom"
    family = "TIME_SERIES_MOMENTUM"

    def __init__(self, lookback: int, allow_short: bool, rebalance_hour: int = 0) -> None:
        if lookback < 1 or not 0 <= rebalance_hour < 24:
            raise ValueError("require lookback >= 1 and 0 <= rebalance_hour < 24")
        self.lookback, self.allow_short, self.rebalance_hour = lookback, allow_short, rebalance_hour
        self._closes: deque[float] = deque(maxlen=lookback + 1)
        self._target: int | None = None

    def params(self) -> dict[str, float | int | bool]:
        return {
            "lookback": self.lookback,
            "allow_short": self.allow_short,
            "rebalance_hour": self.rebalance_hour,
        }

    def update(self, bar: BarView) -> int | None:
        self._closes.append(bar.close)
        if len(self._closes) <= self.lookback or _close_hour(bar) != self.rebalance_hour:
            return self._target
        past = self._closes[0]
        if bar.close > past:
            self._target = 1
        elif bar.close < past:
            self._target = -1 if self.allow_short else 0
        else:
            self._target = 0
        return self._target


class IntradayMomentum:
    """The first UTC hour's return sets the direction held over the last UTC hour.

    Source: Shen, Urquhart and Wang (2022), first half-hour predicting the last half-hour on a
    volume clock; this is the hourly, calendar-clock version (declared simplification).
    """

    name = "intraday_mom"
    family = "INTRADAY_MOMENTUM"

    def __init__(self, allow_short: bool = True) -> None:
        self.allow_short = allow_short
        self._first: int | None = None

    def params(self) -> dict[str, float | int | bool]:
        return {"allow_short": self.allow_short}

    def update(self, bar: BarView) -> int | None:
        hour = _close_hour(bar)
        if hour == 1:  # the 00:00-01:00 bar just closed; its open is the previous day's close
            self._first = (bar.close > bar.open) - (bar.close < bar.open)
        if self._first is None:
            return None
        if hour == 23:  # hold through the 23:00-24:00 bar
            return self._first if (self._first > 0 or self.allow_short) else 0
        return 0


class TimeOfDay:
    """Long from ``enter_hour`` to ``exit_hour`` UTC every day (calendar-anomaly test).

    Source: Quantpedia's in-sample 21:00-23:00 UTC finding; Baur, Cahill, Godfrey and Liu report
    no persistent time-of-day effect, so this is a falsification test.
    """

    name = "time_of_day"
    family = "SEASONALITY"

    def __init__(self, enter_hour: int, exit_hour: int) -> None:
        if not 0 <= enter_hour < exit_hour <= 23:
            raise ValueError("require 0 <= enter_hour < exit_hour <= 23")
        self.enter_hour, self.exit_hour = enter_hour, exit_hour

    def params(self) -> dict[str, float | int | bool]:
        return {"enter_hour": self.enter_hour, "exit_hour": self.exit_hour}

    def update(self, bar: BarView) -> int | None:
        return 1 if self.enter_hour <= _close_hour(bar) < self.exit_hour else 0


class ShortTermReversal:
    """Fade a ``horizon``-bar move beyond ``k`` trailing standard deviations; exit after ``horizon`` bars.

    Sources: De Nicola (2021) negative 1-4 h autocorrelation; Corbet and Katsiampa (2018)
    stronger reversion after falls (hence the long-only variant). Volatility uses the
    ``vol_window`` bar log returns *before* the move, scaled by sqrt(horizon).
    """

    name = "st_reversal"
    family = "MEAN_REVERSION"

    def __init__(self, horizon: int, k: float, allow_short: bool, vol_window: int = 720) -> None:
        if horizon < 1 or k <= 0 or vol_window <= horizon:
            raise ValueError("require horizon >= 1, k > 0 and vol_window > horizon")
        self.horizon, self.k, self.allow_short, self.vol_window = horizon, k, allow_short, vol_window
        self._closes: deque[float] = deque(maxlen=vol_window + 1)
        self._state, self._held = 0, 0

    def params(self) -> dict[str, float | int | bool]:
        return {
            "horizon": self.horizon,
            "k": self.k,
            "allow_short": self.allow_short,
            "vol_window": self.vol_window,
        }

    def update(self, bar: BarView) -> int | None:
        self._closes.append(bar.close)
        if self._state != 0:
            self._held += 1
            if self._held < self.horizon:
                return self._state
            self._state = 0
        if len(self._closes) <= self.vol_window:
            return None
        closes = list(self._closes)
        rets = [math.log(b / a) for a, b in itertools.pairwise(closes)]
        past = rets[: -self.horizon]
        mean = sum(past) / len(past)
        sd = math.sqrt(sum((r - mean) ** 2 for r in past) / (len(past) - 1)) * math.sqrt(self.horizon)
        move = sum(rets[-self.horizon :])
        if sd > 0 and move < -self.k * sd:
            self._state, self._held = 1, 0
        elif sd > 0 and self.allow_short and move > self.k * sd:
            self._state, self._held = -1, 0
        return self._state
