"""MEXC stream parsing, reconnection and REST fallback, without a socket (scripted messages)."""

from __future__ import annotations

import json
import queue
import time
from collections.abc import Iterator
from contextlib import contextmanager

import pandas as pd

from dualquant.data.mexc import MexcPublicClient
from dualquant.paper.stream import Connection, MexcStream, StreamingMexcSource

NOW_NS = 1_792_668_708_000_000_000


def ticker(bid: float, ask: float, venue_ms: int, symbol: str = "BTC_USDT") -> str:
    data = {"symbol": symbol, "bid1": bid, "ask1": ask, "timestamp": venue_ms, "lastPrice": ask}
    return json.dumps({"channel": "push.ticker", "symbol": symbol, "data": data, "ts": venue_ms})


def kline(open_s: int, interval: str = "Min5") -> str:
    data = {"symbol": "BTC_USDT", "interval": interval, "t": open_s, "o": 1, "c": 1, "h": 1, "l": 1}
    return json.dumps({"channel": "push.kline", "symbol": "BTC_USDT", "data": data})


def test_messages_update_the_book_only_when_valid() -> None:
    s = MexcStream("BTC_USDT", "Min5", clock_ns=lambda: NOW_NS)
    s.handle(json.dumps({"channel": "rs.sub.ticker", "data": "success"}))
    s.handle(ticker(81875.8, 81875.9, 1000))
    book = s.book()
    assert book is not None and (book.bid, book.ask, book.venue_ms, book.received_ns) == (
        81875.8,
        81875.9,
        1000,
        NOW_NS,
    )
    for bad in (
        ticker(81876.0, 81875.0, 2000),  # crossed
        ticker(float("nan"), 81875.0, 2000),
        ticker(0.0, 1.0, 2000),
        ticker(1.0, 2.0, 2000, symbol="ETH_USDT"),
        "not json",
        json.dumps({"channel": "push.ticker", "data": {"symbol": "BTC_USDT"}}),
        json.dumps({"channel": "push.unknown"}),
        kline(60, interval="Min1"),
    ):
        s.handle(bad)
    assert s.book() == book and s.stats().invalid == 8
    s.handle(ticker(1.0, 2.0, 500))  # older venue time than the book held: counted, not used
    assert s.book() == book and s.stats().tickers == 2


def test_a_new_kline_open_signals_a_closed_bar() -> None:
    s = MexcStream("BTC_USDT", "Min5")
    s.handle(kline(300))
    s.handle(kline(300))
    assert not s.bar_opened.is_set()  # first sight of a bar and its updates are not a close
    s.handle(kline(0))  # a late push of an older bar never moves the bar back
    assert not s.bar_opened.is_set()
    s.handle(kline(600))
    assert s.bar_opened.is_set()


class FakeConnection:
    def __init__(self, script: list[str | Exception]) -> None:
        self.script, self.sent = script, []  # type: list[str | Exception], list[str]

    def send(self, message: str) -> None:
        self.sent.append(message)

    def recv(self, timeout: float | None = None) -> str | bytes:
        if not self.script:
            time.sleep(min(timeout or 0.01, 0.01))
            raise TimeoutError
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def test_reconnects_after_a_drop_and_resubscribes() -> None:
    first = FakeConnection([ticker(1.0, 2.0, 1000), ConnectionResetError("dropped")])
    second = FakeConnection([ticker(3.0, 4.0, 2000)])
    pending: queue.SimpleQueue[FakeConnection] = queue.SimpleQueue()
    pending.put(first)
    pending.put(second)

    @contextmanager
    def connect() -> Iterator[Connection]:
        yield pending.get_nowait()

    s = MexcStream("BTC_USDT", "Min5", connect=connect, max_backoff_s=0.05)
    with s:
        deadline = time.monotonic() + 5
        while (s.book() is None or s.book().bid != 3.0) and time.monotonic() < deadline:  # type: ignore[union-attr]
            time.sleep(0.01)
    stats = s.stats()
    assert stats.connects == 2 and stats.last_error is not None and "dropped" in stats.last_error
    assert not stats.connected
    subscribed = [json.loads(m)["method"] for m in first.sent + second.sent]
    assert subscribed.count("sub.ticker") == 2 and subscribed.count("sub.kline") == 2


class RestClient(MexcPublicClient):
    def __init__(self) -> None:
        self.calls = 0

    def top_of_book(self, symbol: str) -> tuple[float, float, int]:
        self.calls += 1
        return 10.0, 11.0, 7


def test_streaming_source_serves_fresh_books_and_falls_back_to_rest() -> None:
    clock = [NOW_NS]
    stream = MexcStream("BTC_USDT", "Min5", clock_ns=lambda: clock[0])
    rest = RestClient()
    source = StreamingMexcSource(rest, stream, max_age=pd.Timedelta(seconds=10))
    now = pd.Timestamp(NOW_NS, tz="UTC")
    assert source.book(now) == (10.0, 11.0, 7)  # nothing streamed yet
    stream.handle(ticker(81875.8, 81875.9, 1000))
    assert source.book(now + pd.Timedelta(seconds=9)) == (81875.8, 81875.9, 1000)
    assert source.book(now + pd.Timedelta(seconds=11)) == (10.0, 11.0, 7)  # stale stream book
    assert source.book(now - pd.Timedelta(seconds=1)) == (10.0, 11.0, 7)  # from the future
    assert source.served == {"stream": 1, "rest": 3} and rest.calls == 3
    assert source.name == "MEXC:BTC_USDT:Min5"
