"""Market sources for paper/shadow sessions: live MEXC public data or a recorded replay.

A source only *reads*: closed bars, recent funding settlements and the top of the book. It
has no order, account or key path (spec §6.1: data and execution adapters are distinct).
"""

from __future__ import annotations

import time
from decimal import Decimal
from typing import Protocol

import pandas as pd

from dualquant.common.errors import DataError
from dualquant.data.mexc import INTERVAL_SECONDS, MexcPublicClient

BAR_COLUMNS = ("open", "high", "low", "close", "volume")
NO_DELAY = pd.Timedelta(0)


class MarketSource(Protocol):
    name: str
    freq: pd.Timedelta

    def bars(self, start_open: pd.Timestamp, stop_open: pd.Timestamp) -> pd.DataFrame:
        """Bars with open time in [start_open, stop_open), oldest first."""
        ...

    def funding(self, now: pd.Timestamp) -> tuple[tuple[int, Decimal], ...]:
        """Recent settlements published at or before ``now`` as (settlement ns, rate)."""
        ...

    def book(self, now: pd.Timestamp) -> tuple[float, float, int]:
        """Best bid, best ask and the venue timestamp (ms) of that book."""
        ...


def _settlements(frame: pd.DataFrame) -> tuple[tuple[int, Decimal], ...]:
    stamps = pd.DatetimeIndex(frame.index).as_unit("ns").asi8  # type: ignore[attr-defined]
    return tuple((int(t), Decimal(str(r))) for t, r in zip(stamps, frame["funding_rate"], strict=True))


class MexcSource:
    """Live MEXC Futures public endpoints (read-only, unauthenticated)."""

    def __init__(self, client: MexcPublicClient, symbol: str = "BTC_USDT", interval: str = "Min5") -> None:
        if interval not in INTERVAL_SECONDS:
            raise ValueError(f"unsupported interval {interval}")
        self.client, self.symbol, self.interval = client, symbol, interval
        self.freq = pd.Timedelta(seconds=INTERVAL_SECONDS[interval])
        self.name = f"MEXC:{symbol}:{interval}"
        self.last_received_ns: int | None = None  # local receipt time of the last book served

    def bars(self, start_open: pd.Timestamp, stop_open: pd.Timestamp) -> pd.DataFrame:
        frame = self.client.klines(
            self.symbol, self.interval, int(start_open.timestamp()), int(stop_open.timestamp())
        )
        return frame[list(BAR_COLUMNS)]

    def funding(self, now: pd.Timestamp) -> tuple[tuple[int, Decimal], ...]:
        frame = self.client.latest_funding(self.symbol)
        return _settlements(frame[frame.index <= now])

    def book(self, now: pd.Timestamp) -> tuple[float, float, int]:
        book = self.client.top_of_book(self.symbol)
        # receipt time, taken after the round trip: the venue stamped the book before it
        self.last_received_ns = time.time_ns()
        return book


class ReplaySource:
    """Recorded bars and funding served as if live: only data closed before ``now`` is visible.

    Used by tests and by shadow replays of a recorded period. ``fail`` lets a test inject
    connection losses: the listed call numbers raise ``DataError("MEXC_UNREACHABLE")``.
    """

    def __init__(
        self,
        bars: pd.DataFrame,
        freq: pd.Timedelta,
        funding: pd.DataFrame | None = None,
        *,
        half_spread: float = 0.05,
        fail: frozenset[int] = frozenset(),
        funding_delay: pd.Timedelta = NO_DELAY,
        name: str = "REPLAY",
    ) -> None:
        self._bars, self.freq, self._funding = bars[list(BAR_COLUMNS)].copy(), freq, funding
        self._half_spread, self._fail, self._calls = half_spread, fail, 0
        self._funding_delay = funding_delay
        self.name = name

    def _call(self) -> None:
        self._calls += 1
        if self._calls in self._fail:
            raise DataError("MEXC_UNREACHABLE", f"injected connection loss on call {self._calls}")

    def bars(self, start_open: pd.Timestamp, stop_open: pd.Timestamp) -> pd.DataFrame:
        self._call()
        idx = self._bars.index
        return self._bars[(idx >= start_open) & (idx < stop_open)]

    def funding(self, now: pd.Timestamp) -> tuple[tuple[int, Decimal], ...]:
        self._call()
        if self._funding is None:
            return ()
        return _settlements(self._funding[self._funding.index + self._funding_delay <= now])

    def revise(self, ts: pd.Timestamp, **values: float) -> None:
        """Change an already published bar, as a venue may do after late trades."""
        for column, value in values.items():
            self._bars.loc[ts, column] = value

    def drop(self, stamps: pd.DatetimeIndex) -> None:
        """Remove bars the venue never publishes (a gap in the sequence)."""
        self._bars = self._bars.drop(stamps)

    def book(self, now: pd.Timestamp) -> tuple[float, float, int]:
        self._call()
        visible = self._bars[self._bars.index + self.freq <= now]
        if not len(visible):
            raise DataError("NO_BOOK", "no closed bar yet")
        mid = float(visible["close"].iloc[-1])
        return mid - self._half_spread, mid + self._half_spread, int(now.value // 1_000_000)
