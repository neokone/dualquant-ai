"""Convert OHLCV bars into a bid/ask quote path for execution against a spread (spec §10).

OHLCV bars do not reveal whether the high or the low came first. The path used here is
declared and reported (``INTRABAR_PATH_ASSUMED``): down bars go O→H→L→C and up bars go
O→L→H→C, i.e. each bar visits its adverse extreme for a trend follower first. Quotes are
timestamped inside the bar interval, so nothing is visible before the market produced it.
"""

from __future__ import annotations

from decimal import Decimal

import numpy as np
import pandas as pd
from nautilus_trader.model.data import QuoteTick
from nautilus_trader.model.instruments import Instrument
from nautilus_trader.model.objects import Price, Quantity

PATH_RULE = "down:O-H-L-C up:O-L-H-C, quotes at 0, 1/4, 2/4, 3/4 of the bar"


def bars_to_quotes(
    frame: pd.DataFrame, instrument: Instrument, spread: Decimal, size: Decimal, freq: pd.Timedelta
) -> list[QuoteTick]:
    if spread <= 0:
        raise ValueError("spread must be positive: a zero spread hides a real cost")
    tick = instrument.price_increment.as_decimal()
    half = max(tick, (spread / 2 / tick).to_integral_value() * tick)
    precision = instrument.price_precision
    qsize = Quantity(float(size), instrument.size_precision)
    starts = pd.DatetimeIndex(frame.index).as_unit("ns").asi8  # type: ignore[attr-defined]
    step = int(freq.value) // 4
    o, h, lo, c = (frame[k].to_numpy(dtype=float) for k in ("open", "high", "low", "close"))
    up = c >= o
    first = np.where(up, lo, h)
    second = np.where(up, h, lo)
    quotes: list[QuoteTick] = []
    for i, start in enumerate(starts):
        for j, mid in enumerate((o[i], first[i], second[i], c[i])):
            m = Decimal(str(float(mid)))
            m = (m / tick).to_integral_value() * tick
            bid = max(tick, m - half)
            ask = max(bid + tick, m + half)
            ts = int(start) + j * step
            quotes.append(
                QuoteTick(
                    instrument_id=instrument.id,
                    bid_price=Price(float(bid), precision),
                    ask_price=Price(float(ask), precision),
                    bid_size=qsize,
                    ask_size=qsize,
                    ts_event=ts,
                    ts_init=ts,
                )
            )
    return quotes
