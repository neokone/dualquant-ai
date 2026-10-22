from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from dualquant.statistics.leakage import probe_causality
from dualquant.strategies.catalog import RND_BASELINES, RND_CATALOG
from dualquant.strategies.signals import (
    NS_PER_HOUR,
    BarView,
    IntradayMomentum,
    ShortTermReversal,
    TimeOfDay,
    TimeSeriesMomentum,
)

T0 = pd.Timestamp("2024-01-01", tz="UTC").value  # a midnight


def bar(close: float, hour_close: int, day: int = 0, open_: float | None = None) -> BarView:
    o = close if open_ is None else open_
    return BarView(o, max(o, close), min(o, close), close, T0 + (day * 24 + hour_close) * NS_PER_HOUR)


def hourly_frame(n: int, seed: int = 3) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    close = 100 * np.exp(np.cumsum(rng.normal(0, 0.01, n)))
    open_ = np.r_[100.0, close[:-1]]
    index = pd.date_range("2024-01-01", periods=n, freq="1h", tz="UTC")
    return pd.DataFrame(
        {
            "open": open_,
            "high": np.maximum(open_, close) * 1.001,
            "low": np.minimum(open_, close) * 0.999,
            "close": close,
        },
        index=index,
    )


def test_time_signals_refuse_bars_without_a_clock() -> None:
    for model in (IntradayMomentum(), TimeOfDay(21, 23), TimeSeriesMomentum(1, True)):
        model.update(BarView(1, 1, 1, 1, T0 + NS_PER_HOUR))  # warm
        with pytest.raises(ValueError, match="close time"):
            for _ in range(3):
                model.update(BarView(1, 1, 1, 1))


def test_tsmom_rebalances_only_at_the_rebalance_hour() -> None:
    m = TimeSeriesMomentum(lookback=3, allow_short=True, rebalance_hour=0)
    outs = [m.update(bar(c, h)) for c, h in [(10, 21), (11, 22), (12, 23), (13, 24)]]
    assert outs == [None, None, None, 1]  # first full look-back at 00:00 UTC: 13 > 10
    assert m.update(bar(5, 1, day=1)) == 1  # falls hard, but not a rebalance hour
    for h in range(2, 24):
        m.update(bar(5, h, day=1))
    assert m.update(bar(4, 24, day=1)) == -1  # 4 < close three bars back
    long_only = TimeSeriesMomentum(lookback=1, allow_short=False)
    long_only.update(bar(10, 23))
    assert long_only.update(bar(9, 24)) == 0


def test_intraday_momentum_holds_only_the_last_hour() -> None:
    m = IntradayMomentum(allow_short=True)
    assert m.update(bar(100, 0)) is None
    assert m.update(bar(101, 1, open_=100)) == 0  # first hour up
    assert all(m.update(bar(101, h)) == 0 for h in range(2, 23))
    assert m.update(bar(101, 23)) == 1  # hold 23:00-24:00 in the first hour's direction
    assert m.update(bar(101, 24)) == 0
    assert m.update(bar(99, 25, open_=101)) == 0  # next day: first hour down
    assert m.update(bar(99, 23, day=1)) == -1


def test_time_of_day_window() -> None:
    m = TimeOfDay(21, 23)
    assert [m.update(bar(1, h)) for h in (20, 21, 22, 23, 24)] == [0, 1, 1, 0, 0]
    with pytest.raises(ValueError):
        TimeOfDay(23, 21)


def test_reversal_enters_after_an_extreme_fall_and_exits_after_the_horizon() -> None:
    m = ShortTermReversal(horizon=2, k=2.0, allow_short=False, vol_window=10)
    rng = np.random.default_rng(1)
    price, outs = 100.0, []
    for i in range(11):
        price *= float(np.exp(rng.normal(0, 0.001)))
        outs.append(m.update(bar(price, i)))
    assert outs[:10] == [None] * 10 and outs[10] == 0
    assert m.update(bar(price * 0.95, 11)) == 1  # a 5 % two-bar fall vs 0.1 % hourly noise
    assert m.update(bar(price * 0.95, 12)) == 1
    assert m.update(bar(price * 0.95, 13)) == 0  # held exactly ``horizon`` bars
    up = ShortTermReversal(horizon=1, k=2.0, allow_short=False, vol_window=10)
    for i in range(11):
        up.update(bar(100 * (1.0005 if i % 2 else 0.9995), i))
    assert up.update(bar(120, 11)) == 0  # long-only: a spike up is not shorted


@pytest.mark.parametrize("name", [n for n in RND_CATALOG if n not in RND_BASELINES])
def test_rnd_signals_are_causal(name: str) -> None:
    frame = hourly_frame(1600)
    findings = probe_causality(lambda _f: RND_CATALOG[name].make_signal(), frame, cuts=[900, 1200, 1500])
    assert findings == []


def test_rnd_catalogue_is_preregistered() -> None:
    hyps = {e.hypothesis_id for e in RND_CATALOG.values()}
    assert hyps == {"H-RND_BASELINES", "H-TSMOM", "H-INTRADAY_MOM", "H-TIME_OF_DAY", "H-ST_REVERSAL"}
    assert {RND_CATALOG[n].stop_atr for n in RND_CATALOG if n.startswith("tsmom")} == {12.0}
