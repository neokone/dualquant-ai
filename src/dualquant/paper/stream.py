"""MEXC Futures public WebSocket: top of book and bar-close notices for paper/shadow sessions.

Read-only and unauthenticated (``wss://contract.mexc.com/edge``, channels ``sub.ticker`` and
``sub.kline``). REST stays the source of truth for closed bars and funding: the stream only

- keeps the best bid/ask fresh without a 0.4-0.7 s REST round trip per read (measured from
  the research container), so the price collar compares against a recent book;
- signals that the venue opened a new bar, so the loop can fetch the closed one at once.

A message is used only if it parses, names the subscribed symbol and carries a finite,
uncrossed book; anything else is counted and dropped. The connection is kept alive with the
venue's ``ping`` and re-opened with capped exponential backoff after any failure. A book older
than ``max_age`` is never served: ``StreamingMexcSource.book`` falls back to REST, so a silent
stream degrades to the REST behaviour instead of feeding stale prices.
"""

from __future__ import annotations

import json
import math
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Any, Protocol

import pandas as pd

from dualquant.data.mexc import MexcPublicClient
from dualquant.paper.feed import MexcSource

WS_URL = "wss://contract.mexc.com/edge"
MAX_BOOK_AGE = pd.Timedelta(seconds=10)  # older stream books are never served
PING_EVERY_S = 15.0  # the venue drops connections silent for about a minute


class Connection(Protocol):
    def send(self, message: str) -> None: ...

    def recv(self, timeout: float | None = None) -> str | bytes: ...


Connect = Callable[[], AbstractContextManager[Connection]]


@dataclass(frozen=True, slots=True)
class Book:
    bid: float
    ask: float
    venue_ms: int
    received_ns: int  # local wall clock (ns) when the message arrived


@dataclass(frozen=True, slots=True)
class StreamStats:
    connected: bool
    connects: int
    tickers: int
    klines: int
    invalid: int
    last_error: str | None


def _default_connect() -> AbstractContextManager[Connection]:
    from websockets.sync.client import connect  # noqa: PLC0415 (optional transport)

    # proxy and CA bundle come from the environment (HTTPS_PROXY, SSL_CERT_FILE)
    return connect(WS_URL, open_timeout=15, close_timeout=5, max_size=2**20)


class MexcStream:
    """Background reader of one symbol's ticker and kline pushes (thread-safe snapshots)."""

    def __init__(
        self,
        symbol: str = "BTC_USDT",
        interval: str = "Min5",
        *,
        connect: Connect = _default_connect,
        clock_ns: Callable[[], int] = time.time_ns,
        max_backoff_s: float = 30.0,
    ) -> None:
        self.symbol, self.interval = symbol, interval
        self._connect, self._clock_ns, self._max_backoff_s = connect, clock_ns, max_backoff_s
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self.bar_opened = threading.Event()  # set when the venue starts a new bar
        self._book: Book | None = None
        self._bar_open_s: int | None = None
        self._connected = False
        self._counts = {"connects": 0, "tickers": 0, "klines": 0, "invalid": 0}
        self._last_error: str | None = None
        self._thread = threading.Thread(target=self._run, name="dualquant-mexc-stream", daemon=True)

    # lifecycle -----------------------------------------------------------------------------
    def start(self) -> MexcStream:
        self._thread.start()
        return self

    def stop(self, timeout: float = 10.0) -> None:
        self._stop.set()
        self._thread.join(timeout=timeout)

    def __enter__(self) -> MexcStream:
        return self.start()

    def __exit__(self, *exc: object) -> None:
        self.stop()

    # snapshots -----------------------------------------------------------------------------
    def book(self) -> Book | None:
        with self._lock:
            return self._book

    def stats(self) -> StreamStats:
        with self._lock:
            return StreamStats(self._connected, **self._counts, last_error=self._last_error)

    # message handling (pure: unit-tested without a socket) ---------------------------------
    def handle(self, raw: str | bytes) -> None:
        received = self._clock_ns()
        try:
            msg = json.loads(raw)
            channel = msg.get("channel")
            if channel == "push.ticker":
                self._on_ticker(msg["data"], received)
            elif channel == "push.kline":
                self._on_kline(msg["data"])
            elif channel not in {"pong", "rs.sub.ticker", "rs.sub.kline"}:
                raise ValueError(f"unexpected channel {channel!r}")
        except (ValueError, KeyError, TypeError) as exc:
            with self._lock:
                self._counts["invalid"] += 1
                self._last_error = f"invalid message: {exc}"

    def _on_ticker(self, data: dict[str, Any], received: int) -> None:
        if data["symbol"] != self.symbol:
            raise ValueError(f"ticker for {data['symbol']}")
        bid, ask, venue_ms = float(data["bid1"]), float(data["ask1"]), int(data["timestamp"])
        if not (math.isfinite(bid) and math.isfinite(ask)) or not 0 < bid < ask:
            raise ValueError(f"crossed or invalid book {bid} / {ask}")
        with self._lock:
            self._counts["tickers"] += 1
            if self._book is None or venue_ms >= self._book.venue_ms:  # never move back in time
                self._book = Book(bid, ask, venue_ms, received)

    def _on_kline(self, data: dict[str, Any]) -> None:
        if data["symbol"] != self.symbol or data["interval"] != self.interval:
            raise ValueError(f"kline for {data['symbol']} {data['interval']}")
        opened = int(data["t"])
        with self._lock:
            self._counts["klines"] += 1
            advanced = self._bar_open_s is not None and opened > self._bar_open_s
            if self._bar_open_s is None or opened > self._bar_open_s:
                self._bar_open_s = opened
        if advanced:
            self.bar_opened.set()

    # connection loop -----------------------------------------------------------------------
    def _messages(self, conn: Connection) -> Iterator[str | bytes]:
        last_ping = time.monotonic()
        while not self._stop.is_set():
            if time.monotonic() - last_ping >= PING_EVERY_S:
                conn.send(json.dumps({"method": "ping"}))
                last_ping = time.monotonic()
            try:
                yield conn.recv(timeout=1.0)
            except TimeoutError:
                continue

    def _session(self) -> None:
        with self._connect() as conn:
            for method, param in (
                ("sub.ticker", {"symbol": self.symbol}),
                ("sub.kline", {"symbol": self.symbol, "interval": self.interval}),
            ):
                conn.send(json.dumps({"method": method, "param": param}))
            with self._lock:
                self._connected = True
                self._counts["connects"] += 1
            for raw in self._messages(conn):
                self.handle(raw)

    def _run(self) -> None:
        backoff = min(1.0, self._max_backoff_s)
        while not self._stop.is_set():
            started = time.monotonic()
            try:
                self._session()
            except Exception as exc:  # any transport failure means reconnect
                with self._lock:
                    self._last_error = f"{type(exc).__name__}: {exc}"
            with self._lock:
                self._connected = False
            if time.monotonic() - started > 60:
                backoff = min(1.0, self._max_backoff_s)  # the last connection was healthy for a while
            if self._stop.wait(backoff):
                return
            backoff = min(backoff * 2, self._max_backoff_s)


class StreamingMexcSource(MexcSource):
    """``MexcSource`` whose book comes from the stream while it is fresh, else from REST.

    Same ``name`` as the REST source: the transport does not change what a session decides on,
    so journals written with either resume with the other."""

    def __init__(
        self,
        client: MexcPublicClient,
        stream: MexcStream,
        *,
        max_age: pd.Timedelta = MAX_BOOK_AGE,
    ) -> None:
        super().__init__(client, stream.symbol, stream.interval)
        self.stream, self.max_age = stream, max_age
        self.served = {"stream": 0, "rest": 0}

    def book(self, now: pd.Timestamp) -> tuple[float, float, int]:
        book = self.stream.book()
        if book is not None and 0 <= now.value - book.received_ns <= self.max_age.value:
            self.served["stream"] += 1
            self.last_received_ns = book.received_ns
            return book.bid, book.ask, book.venue_ms
        self.served["rest"] += 1
        return super().book(now)  # sets last_received_ns after the REST round trip
