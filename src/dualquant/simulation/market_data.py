"""Convert OHLCV bars into a bid/ask quote path for execution against a spread (spec §10).

OHLCV bars do not reveal whether the high or the low came first. The path used here is
declared and reported (``INTRABAR_PATH_ASSUMED``): down bars go O→H→L→C and up bars go
O→L→H→C, i.e. each bar visits its adverse extreme for a trend follower first.

Timing (results version 2, see ``dualquant.RESULTS_VERSION``). Nautilus processes data before
timers at an equal timestamp, closes time bars on the right (a quote stamped at the close
belongs to the closing bar) and executes an order on the first data point at or after its
arrival (submission + latency). Each bar therefore yields five quotes:

- open at ``start + open_offset`` with ``open_offset`` > the order latency, so an order sent at
  the previous close fills at this bar's open, the first trade after the decision;
- first extreme, second extreme and close at 1/4, 2/4 and 3/4 of the bar;
- a closing mark at ``start + step`` repeating the close: it advances the clock to the bar close,
  so the decision fires at the close in both the backtest and the paper feed, and the bar's
  OHLC is unchanged.

Version 1 stamped the open at the bar start: it entered the previous bar, the decision at that
close saw it, and market orders filled at the first intrabar extreme 1/4 bar later.
"""

from __future__ import annotations

from decimal import Decimal

import numpy as np
import pandas as pd
from nautilus_trader.model.data import QuoteTick
from nautilus_trader.model.instruments import Instrument
from nautilus_trader.model.objects import Price, Quantity

PATH_RULE = (
    "down:O-H-L-C up:O-L-H-C; open at start+latency+1ms, extremes and close at 1/4, 2/4, 3/4,"
    " closing mark at the bar close; market orders fill at the next bar open"
)


def bars_to_quotes(
    frame: pd.DataFrame,
    instrument: Instrument,
    spread: Decimal,
    size: Decimal,
    freq: pd.Timedelta,
    *,
    open_offset_ns: int = 1,
) -> list[QuoteTick]:
    if spread <= 0:
        raise ValueError("spread must be positive: a zero spread hides a real cost")
    step = int(freq.value) // 4
    if not 0 < open_offset_ns < step:
        raise ValueError(f"open offset {open_offset_ns} ns must be inside the first quarter of the bar")
    tick = instrument.price_increment.as_decimal()
    half = max(tick, (spread / 2 / tick).to_integral_value() * tick)
    precision = instrument.price_precision
    qsize = Quantity(float(size), instrument.size_precision)
    starts = pd.DatetimeIndex(frame.index).as_unit("ns").asi8  # type: ignore[attr-defined]
    offsets = (open_offset_ns, step, 2 * step, 3 * step, int(freq.value))
    o, h, lo, c = (frame[k].to_numpy(dtype=float) for k in ("open", "high", "low", "close"))
    up = c >= o
    first = np.where(up, lo, h)
    second = np.where(up, h, lo)
    quotes: list[QuoteTick] = []
    for i, start in enumerate(starts):
        for offset, mid in zip(offsets, (o[i], first[i], second[i], c[i], c[i]), strict=True):
            m = Decimal(str(float(mid)))
            m = (m / tick).to_integral_value() * tick
            bid = max(tick, m - half)
            ask = max(bid + tick, m + half)
            ts = int(start) + offset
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
