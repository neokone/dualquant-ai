from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from dualquant.features.indicators import ATR, EMA, Channel, ZScore, channel_series, ema_series, zscore_series
from dualquant.strategies.signals import (
    BarView,
    BuyAndHold,
    FlatBaseline,
    MeanReversion,
    RangeBreakout,
    TrendMomentum,
)

prices = st.lists(st.floats(min_value=1.0, max_value=1e5, allow_nan=False), min_size=5, max_size=120)


@settings(max_examples=60, deadline=None)
@given(prices, st.integers(min_value=1, max_value=20))
def test_online_ema_matches_batch(xs: list[float], period: int) -> None:
    ema, ref = EMA(period), ema_series(pd.Series(xs), period)
    for i, x in enumerate(xs):
        ema.update(x)
        if np.isnan(ref.iloc[i]):
            assert ema.value is None
        else:
            assert ema.value == pytest.approx(ref.iloc[i], rel=1e-9)


@settings(max_examples=60, deadline=None)
@given(prices, st.integers(min_value=1, max_value=10))
def test_channel_excludes_current_bar(xs: list[float], period: int) -> None:
    hi, lo = pd.Series(xs) * 1.01, pd.Series(xs) * 0.99
    ch = Channel(period)
    ref_u, ref_l = channel_series(hi, lo, period)
    for i in range(len(xs)):
        ch.update(hi.iloc[i], lo.iloc[i])
        if np.isnan(ref_u.iloc[i]):
            assert ch.upper is None
        else:
            assert ch.upper == pytest.approx(ref_u.iloc[i]) and ch.lower == pytest.approx(ref_l.iloc[i])


@settings(max_examples=60, deadline=None)
@given(prices, st.integers(min_value=2, max_value=15))
def test_online_zscore_matches_batch(xs: list[float], period: int) -> None:
    z, ref = ZScore(period), zscore_series(pd.Series(xs), period)
    for i, x in enumerate(xs):
        z.update(x)
        if np.isnan(ref.iloc[i]):
            assert z.value is None
        else:
            assert z.value == pytest.approx(ref.iloc[i], rel=1e-6, abs=1e-9)


def test_future_bars_do_not_change_past_signals() -> None:
    """Negative leakage test: appending bars never alters decisions already taken."""
    rng = np.random.default_rng(0)
    closes = 100 * np.exp(np.cumsum(rng.normal(0, 0.01, 300)))
    bars = [BarView(c, c * 1.002, c * 0.998, c) for c in closes]
    for make in (
        lambda: TrendMomentum(5, 20),
        lambda: RangeBreakout(20, 10),
        lambda: MeanReversion(20, 2.0, 0.5),
    ):
        short = [make_sig.update(b) for make_sig in [make()] for b in bars[:200]]
        full_sig = make()
        full = [full_sig.update(b) for b in bars]
        assert full[:200] == short


def test_atr_and_invalid_inputs() -> None:
    atr = ATR(3)
    for h, lo, c in [(11, 9, 10), (12, 10, 11), (13, 11, 12)]:
        atr.update(h, lo, c)
    assert atr.value == pytest.approx(2.0)
    with pytest.raises(ValueError):
        atr.update(9, 10, 9.5)
    with pytest.raises(ValueError):
        EMA(3).update(float("nan"))
    with pytest.raises(ValueError):
        TrendMomentum(20, 10)


def test_baselines() -> None:
    bar = BarView(1, 1, 1, 1)
    assert FlatBaseline().update(bar) == 0 and BuyAndHold().update(bar) == 1


def test_breakout_states() -> None:
    sig = RangeBreakout(3, 2)
    seq = [BarView(10, 10.5, 9.5, 10)] * 3 + [BarView(10, 12, 10, 11.5), BarView(11, 11.2, 9, 9.2)]
    out = [sig.update(b) for b in seq]
    assert out[:3] == [None, None, None] and out[3] == 1 and out[4] == -1
