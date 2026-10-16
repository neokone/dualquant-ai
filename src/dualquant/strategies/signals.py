"""Signal models: pure, causal state machines fed with one closed bar at a time (spec §12.2).

``update`` returns the *target* position direction (-1, 0, +1) or ``None`` while warming up.
Signals never see the account, the risk limits or future bars; sizing and risk live elsewhere.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from dualquant.features.indicators import EMA, Channel, ZScore


@dataclass(frozen=True, slots=True)
class BarView:
    open: float
    high: float
    low: float
    close: float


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
