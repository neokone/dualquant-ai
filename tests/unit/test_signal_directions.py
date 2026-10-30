"""Every catalogued signal trades the side its hypothesis says, on a series built to show it.

Trend, breakout and time-series momentum must be long in a steady rise (short in a steady fall
when they may short); mean reversion and short-term reversal must fade an extreme move. A sign
error anywhere in a signal would make a REJECTED verdict meaningless, so each family is pinned.
"""

from __future__ import annotations

import math

import pandas as pd
import pytest

from dualquant.strategies.catalog import CATALOG, RND_CATALOG, XASSET_CATALOG
from dualquant.strategies.signals import NS_PER_HOUR, BarView

T0 = pd.Timestamp("2024-01-01", tz="UTC").value
MOMENTUM = {"TREND_MOMENTUM", "RANGE_BREAKOUT", "TIME_SERIES_MOMENTUM"}
REVERSION = {"MEAN_REVERSION"}


def run(make, closes: list[float]) -> int | None:  # type: ignore[no-untyped-def]
    sig = make()
    out = None
    prev = closes[0]
    for i, c in enumerate(closes):
        out = sig.update(
            BarView(prev, max(prev, c) * 1.0005, min(prev, c) * 0.9995, c, T0 + (i + 1) * NS_PER_HOUR)
        )
        prev = c
    return out


def trend(n: int, step: float) -> list[float]:
    # ends on a midnight close so daily-rebalanced signals act on the last bar
    n += (-n) % 24
    return [100.0 * math.exp(step * i + 0.002 * math.sin(i)) for i in range(n)]


def spike(n: int, jump: float) -> list[float]:
    base = [100.0 * math.exp(0.002 * math.sin(i)) for i in range(n)]
    return [*base, base[-1] * math.exp(jump)]


ENTRIES = {**CATALOG, **RND_CATALOG, **XASSET_CATALOG}


@pytest.mark.parametrize("name", sorted(n for n, e in ENTRIES.items() if e.make_signal().family in MOMENTUM))
def test_momentum_follows_the_trend(name: str) -> None:
    make = ENTRIES[name].make_signal
    allow_short = make().params().get("allow_short", True)
    assert run(make, trend(1500, 0.001)) == 1
    assert run(make, trend(1500, -0.001)) == (-1 if allow_short else 0)


@pytest.mark.parametrize("name", sorted(n for n, e in ENTRIES.items() if e.make_signal().family in REVERSION))
def test_reversion_fades_the_extreme(name: str) -> None:
    make = ENTRIES[name].make_signal
    allow_short = make().params().get("allow_short", True)
    assert run(make, spike(800, -0.05)) == 1
    assert run(make, spike(800, 0.05)) == (-1 if allow_short else 0)
