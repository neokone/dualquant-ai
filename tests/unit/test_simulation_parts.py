from __future__ import annotations

from decimal import Decimal

import pandas as pd
import pytest

from dualquant.common.deterministic import SeedRegistry
from dualquant.common.events import EngineId
from dualquant.data.synthetic import random_walk_bars
from dualquant.instruments.nautilus_factory import build_instrument
from dualquant.simulation.carry import NS_PER_HOUR, CarrySchedule
from dualquant.simulation.market_data import bars_to_quotes
from tests.engines_helpers import spec


def test_carry_boundaries_and_triple_weekday() -> None:
    s = CarrySchedule("XAUUSD.SIM", 24, 21, Decimal("0.0002"), Decimal("0.00005"), Decimal(1), "USD", 3)
    wed_21h = pd.Timestamp("2024-01-03 21:00", tz="UTC").value
    assert s.boundary_at_or_before(wed_21h) == wed_21h
    assert s.boundary_at_or_before(wed_21h - 1) == wed_21h - 24 * NS_PER_HOUR
    assert s.factor(wed_21h) == 3 and s.factor(wed_21h - 24 * NS_PER_HOUR) == 1
    f = CarrySchedule("BTC_USDT.MEXC", 8, 0, Decimal("0.0001"), Decimal("-0.0001"), Decimal("0.0001"), "USDT")
    t = pd.Timestamp("2024-01-01 09:30", tz="UTC").value
    assert f.boundary_at_or_before(t) == pd.Timestamp("2024-01-01 08:00", tz="UTC").value


def test_quotes_are_causal_and_cross_the_spread() -> None:
    bars = random_walk_bars(
        SeedRegistry(3),
        "q",
        start="2024-01-01",
        periods=50,
        freq="1min",
        start_price=2000.0,
        vol_per_bar=0.001,
    )
    inst = build_instrument(spec(EngineId.ENGINE_B_GOLD))
    offset = 101_000_000  # latency + 1 ms
    quotes = bars_to_quotes(
        bars, inst, Decimal("0.20"), Decimal(1000), pd.Timedelta(minutes=1), open_offset_ns=offset
    )
    assert len(quotes) == 5 * len(bars)
    for i, start in enumerate(bars.index.asi8):
        block = quotes[5 * i : 5 * i + 5]
        # strictly after the open (orders sent at the previous close arrive first), and the closing
        # mark sits exactly on the close, which Nautilus counts in the closing bar
        assert block[0].ts_event == start + offset and block[-1].ts_event == start + 60_000_000_000
        assert all(start < q.ts_event <= start + 60_000_000_000 for q in block)
        assert all(q.ask_price.as_decimal() - q.bid_price.as_decimal() >= Decimal("0.20") for q in block)
        mids = [(q.bid_price.as_decimal() + q.ask_price.as_decimal()) / 2 for q in block]
        row = bars.iloc[i]
        assert abs(float(mids[0]) - row["open"]) <= 0.01
        assert abs(float(mids[3]) - row["close"]) <= 0.01 and mids[4] == mids[3]
    with pytest.raises(ValueError, match="first quarter"):
        bars_to_quotes(bars, inst, Decimal("0.20"), Decimal(1000), pd.Timedelta(minutes=1), open_offset_ns=0)
    ts = [q.ts_event for q in quotes]
    assert ts == sorted(ts) and len(set(ts)) == len(ts)
