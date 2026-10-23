"""Rebuild the MEXC Spot L2 book and trades from a ``scripts/record_mexc_spot.py`` recording.

Input: ``frames.bin`` (raw protobuf pushes of the aggregated depth and deals channels, each with
its local receipt time) and ``snapshots.jsonl`` (REST snapshots, asked for 5000 levels, served
with 2000 per side, each with its ``lastUpdateId``). Output: rows in the Tardis CSV layout
(``incremental_book_L2`` and ``trades``), one pair of files per symbol and time window, which
hftbacktest's Tardis converter turns into its event format.

The book is rebuilt by version, never by trust:
  * a diff carries ``fromVersion``/``toVersion`` and absolute level quantities (0 removes);
  * the first diff applied after a snapshot must satisfy from <= lastUpdateId + 1 <= to, and
    every later one from == previous to + 1; anything else is a gap, the book is dropped and
    rebuilt from the next snapshot that the following diffs bridge (no rows while unsynced);
  * every recorded snapshot whose version falls inside an applied diff is compared with the
    rebuilt book level by level, except the levels that diff touched (they may have changed
    after the snapshot's version). A difference within 1 % of the mid counts as ``mismatched``;
    beyond it the feed leaves deep levels stale, which is counted apart (``deep_mismatched``);
  * a crossed rebuilt book is counted, never silently fixed.

Trade side. The ``tradeType`` of the aggregated deals channel agrees with the side of the book
the trade printed on only about half of the time (measured on the 2026-10-23 recording, at any
clock offset from -0.5 s to +1 s), so it cannot be the taker side as documented. The converter
therefore writes the side given by the quote rule on the rebuilt book (at or above the best ask:
buy; at or below the best bid: sell), the tick rule inside the spread (Lee and Ready 1991), and
counts how often ``tradeType`` agrees (``trade_type_agrees``).

Each window starts with the whole rebuilt book as an ``is_snapshot`` block, so a window can be
replayed on its own. A rebuild after a gap inside a window (a reconnection) starts a new segment
file, also opening with the whole book: files are named ``<symbol>_<window>_<segment>_...``.
Pure standard library: the hftbacktest environment imports it too.

Wire format (github.com/mexcdevelop/websocket-proto, Apache 2.0): PushDataV3ApiWrapper
{channel=1, symbol=3, sendTime=6, publicAggreDepths=313, publicAggreDeals=314};
PublicAggreDepthsV3Api {asks=1, bids=2, eventType=3, fromVersion=4, toVersion=5};
item {price=1, quantity=2} (strings); PublicAggreDealsV3Api {deals=1}; deal {price=1,
quantity=2, tradeType=3 (documented 1 buy, 2 sell), time=4 (ms), tradeId=5}.
"""

from __future__ import annotations

import json
import math
import struct
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import IO, Any

HEADER = struct.Struct(">qIB")
DEPTH_HEADER = "exchange,symbol,timestamp,local_timestamp,is_snapshot,side,price,amount\n"
TRADE_HEADER = "exchange,symbol,timestamp,local_timestamp,id,side,price,amount\n"
EXCHANGE = "mexc"


def iter_frames(path: Path) -> Iterator[tuple[int, int, bytes]]:
    """(recv_ns, kind, payload) records; a record cut by the end of the file stops the stream."""
    with path.open("rb") as f:
        while True:
            head = f.read(HEADER.size)
            if len(head) < HEADER.size:
                return
            recv, length, kind = HEADER.unpack(head)
            payload = f.read(length)
            if len(payload) < length:
                return
            yield recv, kind, payload


def _varint(b: bytes, i: int) -> tuple[int, int]:
    shift = result = 0
    while True:
        if i >= len(b):
            raise ValueError("truncated varint")
        c = b[i]
        i += 1
        result |= (c & 0x7F) << shift
        if c < 0x80:
            return result, i
        shift += 7
        if shift > 63:
            raise ValueError("varint too long")


def fields(b: bytes) -> Iterator[tuple[int, int | bytes]]:
    """Protobuf fields as (number, value): varints as int, length-delimited as bytes."""
    i, n = 0, len(b)
    while i < n:
        key, i = _varint(b, i)
        number, wire = key >> 3, key & 7
        if wire == 0:
            value, i = _varint(b, i)
            yield number, value
        elif wire == 2:
            length, i = _varint(b, i)
            if i + length > n:
                raise ValueError("truncated field")
            yield number, b[i : i + length]
            i += length
        elif wire == 1:
            i += 8
        elif wire == 5:
            i += 4
        else:
            raise ValueError(f"unsupported wire type {wire}")
        if i > n:
            raise ValueError("truncated field")


@dataclass(slots=True)
class DepthDiff:
    symbol: str
    send_ms: int
    from_v: int
    to_v: int
    bids: list[tuple[float, float, str, str]]  # (price, qty, raw price, raw qty)
    asks: list[tuple[float, float, str, str]]


@dataclass(slots=True)
class Deal:
    symbol: str
    send_ms: int
    time_ms: int
    price: str
    qty: str
    side: int  # +1 taker buy, -1 taker sell
    trade_id: str


def _level(b: bytes) -> tuple[float, float, str, str]:
    price = qty = ""
    for number, value in fields(b):
        if number == 1 and isinstance(value, bytes):
            price = value.decode()
        elif number == 2 and isinstance(value, bytes):
            qty = value.decode()
    return float(price), float(qty), price, qty


def _decode_depth(symbol: str, send_ms: int, body: bytes) -> DepthDiff:
    diff = DepthDiff(symbol, send_ms, -1, -1, [], [])
    for number, value in fields(body):
        if not isinstance(value, bytes):
            continue
        if number == 1:
            diff.asks.append(_level(value))
        elif number == 2:
            diff.bids.append(_level(value))
        elif number == 4:
            diff.from_v = int(value)
        elif number == 5:
            diff.to_v = int(value)
    if diff.from_v < 0 or diff.to_v < diff.from_v:
        raise ValueError(f"depth push without a valid version range: {diff.from_v}..{diff.to_v}")
    return diff


def _decode_deal(symbol: str, send_ms: int, body: bytes) -> Deal:
    deal = Deal(symbol, send_ms, 0, "", "", 0, "")
    for number, value in fields(body):
        if isinstance(value, int):
            if number == 3:
                deal.side = {1: 1, 2: -1}.get(value, 0)
            elif number == 4:
                deal.time_ms = value
        elif number == 1:
            deal.price = value.decode()
        elif number == 2:
            deal.qty = value.decode()
        elif number == 5:
            deal.trade_id = value.decode()
    if deal.side == 0:
        raise ValueError(f"deal with unknown trade type in {symbol}")
    return deal


def decode_push(payload: bytes) -> DepthDiff | list[Deal] | None:
    symbol, send_ms = "", 0
    depth: bytes | None = None
    deals: bytes | None = None
    for number, value in fields(payload):
        if number == 3 and isinstance(value, bytes):
            symbol = value.decode()
        elif number == 6 and isinstance(value, int):
            send_ms = value
        elif number == 313 and isinstance(value, bytes):
            depth = value
        elif number == 314 and isinstance(value, bytes):
            deals = value
    if depth is not None:
        return _decode_depth(symbol, send_ms, depth)
    if deals is not None:
        return [_decode_deal(symbol, send_ms, v) for n, v in fields(deals) if n == 1 and isinstance(v, bytes)]
    return None


@dataclass(slots=True)
class Snapshot:
    version: int
    recv_ns: int
    bids: dict[float, tuple[str, str]]
    asks: dict[float, tuple[str, str]]


def load_snapshots(path: Path) -> dict[str, list[Snapshot]]:
    out: dict[str, list[Snapshot]] = {}
    with path.open(encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            row = json.loads(line)
            body = row["body"]
            snap = Snapshot(
                int(body["lastUpdateId"]),
                int(row["recv_ns"]),
                {float(p): (p, q) for p, q in body["bids"] if float(q) > 0},
                {float(p): (p, q) for p, q in body["asks"] if float(q) > 0},
            )
            out.setdefault(row["symbol"], []).append(snap)
    for snaps in out.values():
        snaps.sort(key=lambda s: s.version)
    return out


@dataclass
class BookStats:
    diffs: int = 0
    applied: int = 0
    stale: int = 0
    gaps: int = 0
    unsynced_diffs: int = 0
    resyncs: int = 0
    verified: int = 0  # snapshots matching the rebuilt book within VERIFY_BAND of the mid
    mismatched: int = 0
    deep_mismatched: int = 0  # differences only beyond the band (levels the feed leaves stale)
    crossed: int = 0
    deals: int = 0
    depth_rows: int = 0
    trade_rows: int = 0
    trades_at_ask: int = 0
    trades_at_bid: int = 0
    trades_inside: int = 0
    trade_type_agrees: int = 0  # MEXC tradeType == quote-rule side (diagnostic only)
    first_recv_ns: int = 0
    last_recv_ns: int = 0
    mismatch_examples: list[str] = field(default_factory=list)


VERIFY_BAND = 0.01  # compare snapshots within 1 % of the mid: far beyond any quoting distance


class Book:
    """One symbol's book rebuilt by version from snapshots and diffs."""

    def __init__(self, symbol: str, snapshots: list[Snapshot]) -> None:
        self.symbol = symbol
        self.snapshots = snapshots
        self.bids: dict[float, tuple[str, str]] = {}
        self.asks: dict[float, tuple[str, str]] = {}
        self.best_bid = -math.inf
        self.best_ask = math.inf
        self.version: int | None = None
        self._next_check = 0  # index of the next snapshot to verify against
        self._resync_version = -1
        self.stats = BookStats()

    def _reset_best(self) -> None:
        self.best_bid = max(self.bids, default=-math.inf)
        self.best_ask = min(self.asks, default=math.inf)

    def _resync(self, diff: DepthDiff) -> bool:
        """Load the snapshot this diff bridges (from <= U + 1 <= to), if one was recorded."""
        for snap in self.snapshots:
            if diff.from_v <= snap.version + 1 <= diff.to_v:
                self.bids, self.asks = dict(snap.bids), dict(snap.asks)
                self._reset_best()
                self.version = snap.version
                self._resync_version = snap.version
                self.stats.resyncs += 1
                return True
        return False

    def apply(self, diff: DepthDiff) -> bool:
        """Apply one diff; True when the book is in sync after it (rows may be emitted)."""
        s = self.stats
        s.diffs += 1
        if self.version is not None and diff.to_v <= self.version:
            s.stale += 1
            return False
        if self.version is not None and diff.from_v != self.version + 1:
            s.gaps += 1
            self.version = None
            self.bids, self.asks = {}, {}
            self._reset_best()
        if self.version is None and not self._resync(diff):
            s.unsynced_diffs += 1
            return False
        bids, asks = self.bids, self.asks
        stale_best = False
        for price, qty, raw_p, raw_q in diff.bids:
            if qty > 0:
                bids[price] = (raw_p, raw_q)
                self.best_bid = max(self.best_bid, price)
            elif bids.pop(price, None) is not None and price == self.best_bid:
                stale_best = True
        for price, qty, raw_p, raw_q in diff.asks:
            if qty > 0:
                asks[price] = (raw_p, raw_q)
                self.best_ask = min(self.best_ask, price)
            elif asks.pop(price, None) is not None and price == self.best_ask:
                stale_best = True
        if stale_best:
            self._reset_best()
        self.version = diff.to_v
        s.applied += 1
        if self.best_bid >= self.best_ask:
            s.crossed += 1
        self._verify(diff)
        return True

    def _verify(self, diff: DepthDiff) -> None:
        """Compare with a recorded snapshot whose version U lies in this diff's range.

        Levels the diff does not touch did not change between U and ``to``, so they must match
        the snapshot exactly; when U == ``to`` every level must match. The comparison covers the
        snapshot's price range (its depth is capped), split at VERIFY_BAND of the mid."""
        snaps = self.snapshots
        while self._next_check < len(snaps) and snaps[self._next_check].version < diff.from_v:
            self._next_check += 1  # passed while unsynced
        if self._next_check >= len(snaps) or snaps[self._next_check].version > diff.to_v:
            return
        snap = snaps[self._next_check]
        self._next_check += 1
        if snap.version == self._resync_version or not snap.bids or not snap.asks:
            return  # the snapshot this book was rebuilt from
        touched = set() if snap.version == diff.to_v else {lv[0] for lv in diff.bids + diff.asks}
        lo, hi = min(snap.bids), max(snap.asks)
        mid = (self.best_bid + self.best_ask) / 2
        bad: list[float] = []
        for mine, ref in ((self.bids, snap.bids), (self.asks, snap.asks)):
            for p in set(mine) | set(ref):
                if lo <= p <= hi and p not in touched:
                    a, b = mine.get(p), ref.get(p)
                    if (float(a[1]) if a else 0.0) != (float(b[1]) if b else 0.0):
                        bad.append(p)
        near = [p for p in bad if abs(p - mid) <= VERIFY_BAND * mid]
        if near:
            self.stats.mismatched += 1
            if len(self.stats.mismatch_examples) < 5:
                self.stats.mismatch_examples.append(f"{self.symbol}@{snap.version}: {sorted(near)[:3]}")
        else:
            self.stats.verified += 1
            self.stats.deep_mismatched += bool(bad)

    def mid(self) -> float | None:
        if not self.bids or not self.asks:
            return None
        return (self.best_bid + self.best_ask) / 2

    def classify(self, price: float, last: tuple[float, int]) -> int:
        """Taker side by the quote rule, the tick rule inside the spread (Lee and Ready 1991)."""
        if price >= self.best_ask:
            self.stats.trades_at_ask += 1
            return 1
        if price <= self.best_bid:
            self.stats.trades_at_bid += 1
            return -1
        self.stats.trades_inside += 1
        last_px, last_side = last
        return 1 if price > last_px else -1 if price < last_px else last_side or 1


@dataclass(frozen=True, slots=True)
class Window:
    name: str
    start_ns: int  # local receipt time, inclusive
    end_ns: int  # exclusive


Opener = Callable[[str, str, str], IO[str]]  # (symbol, window name, "depth" | "trades")


def _open_default(out_dir: Path) -> Opener:
    def opener(symbol: str, window: str, kind: str) -> IO[str]:
        name = "incremental_book_L2" if kind == "depth" else "trades"
        return (out_dir / f"{symbol}_{window}_{name}.csv").open("w", encoding="utf-8", newline="")

    return opener


def session_bounds(frames: Path) -> tuple[int, int]:
    first = last = 0
    for recv, kind, _ in iter_frames(frames):
        if kind == 0:
            first = first or recv
            last = recv
    return first, last


def split_windows(first_ns: int, last_ns: int, warmup_s: float = 10.0) -> list[Window]:
    """Development = first half, test = second half, after a warm-up that skips the frames
    buffered while the opening snapshot was fetched."""
    start = first_ns + int(warmup_s * 1e9)
    if last_ns <= start:
        raise ValueError("recording too short")
    half = start + (last_ns - start) // 2
    return [Window("dev", start, half), Window("test", half, last_ns + 1)]


def convert(  # noqa: PLR0912, PLR0915 (one pass over the recording)
    frames: Path,
    snapshots: Path,
    symbols: list[str],
    windows: list[Window],
    *,
    out_dir: Path | None = None,
    opener: Opener | None = None,
    feed_delay_us: int | None = None,
) -> dict[str, BookStats]:
    """One pass over the recording; writes Tardis-layout CSV rows per symbol and window.

    ``local_timestamp`` is the receipt time here by default (the feed as this host saw it). With
    ``feed_delay_us`` it is the push's ``sendTime`` plus that delay instead: the feed of a client
    hosted next to the venue (windows are still cut on the receipt time, so both feeds of one
    recording cover the same events)."""
    if opener is None:
        if out_dir is None:
            raise ValueError("out_dir or opener is required")
        out_dir.mkdir(parents=True, exist_ok=True)
        opener = _open_default(out_dir)
    snaps = load_snapshots(snapshots)
    books = {s: Book(s, snaps.get(s, [])) for s in symbols}
    files: dict[tuple[str, str], tuple[IO[str], IO[str]]] = {}
    last_ts: dict[str, tuple[int, int]] = {}  # symbol -> (exch_us, local_us) of the last applied diff
    current: dict[str, Window | None] = dict.fromkeys(symbols)
    last_trade: dict[str, tuple[float, int]] = {}
    segment = dict.fromkeys(symbols, 0)  # a resync inside a window starts a new file

    def writers(symbol: str, w: Window) -> tuple[IO[str], IO[str]]:
        name = f"{w.name}_{segment[symbol]}"
        key = (symbol, name)
        if key not in files:
            d, t = opener(symbol, name, "depth"), opener(symbol, name, "trades")
            d.write(DEPTH_HEADER)
            t.write(TRADE_HEADER)
            files[key] = (d, t)
        return files[key]

    def window_of(recv: int) -> Window | None:
        for w in windows:
            if w.start_ns <= recv < w.end_ns:
                return w
        return None

    def dump_snapshot(symbol: str, w: Window) -> None:
        book = books[symbol]
        exch_us, local_us = last_ts[symbol]
        d, _ = writers(symbol, w)
        pre = f"{EXCHANGE},{symbol},{exch_us},{local_us},true,"
        for p in sorted(book.bids, reverse=True):
            raw_p, raw_q = book.bids[p]
            d.write(f"{pre}bid,{raw_p},{raw_q}\n")
        for p in sorted(book.asks):
            raw_p, raw_q = book.asks[p]
            d.write(f"{pre}ask,{raw_p},{raw_q}\n")
        book.stats.depth_rows += len(book.bids) + len(book.asks)

    try:
        for recv, kind, payload in iter_frames(frames):
            if kind != 0:
                continue
            msg = decode_push(payload)
            if msg is None:
                continue
            symbol = msg.symbol if isinstance(msg, DepthDiff) else (msg[0].symbol if msg else "")
            book = books.get(symbol)
            if book is None:
                continue
            st = book.stats
            st.first_recv_ns = st.first_recv_ns or recv
            st.last_recv_ns = recv
            send_ms = msg.send_ms if isinstance(msg, DepthDiff) else msg[0].send_ms
            local_us = recv // 1000 if feed_delay_us is None else send_ms * 1000 + feed_delay_us
            w = window_of(recv)
            if isinstance(msg, DepthDiff):
                resyncs = st.resyncs
                synced = book.apply(msg)
                if not synced:
                    continue
                exch_us = msg.send_ms * 1000
                if w is None:
                    last_ts[symbol] = (exch_us, local_us)
                    current[symbol] = None
                    continue
                if current[symbol] is not w or st.resyncs != resyncs:
                    # new window, or rebuilt after a gap (a new segment): the full book first
                    segment[symbol] = segment[symbol] + 1 if current[symbol] is w else 0
                    last_ts[symbol] = (exch_us, local_us)
                    current[symbol] = w
                    dump_snapshot(symbol, w)
                    continue  # the snapshot already contains this diff
                last_ts[symbol] = (exch_us, local_us)
                d, _ = writers(symbol, w)
                pre = f"{EXCHANGE},{symbol},{exch_us},{local_us},false,"
                for _, _, raw_p, raw_q in msg.bids:
                    d.write(f"{pre}bid,{raw_p},{raw_q}\n")
                for _, _, raw_p, raw_q in msg.asks:
                    d.write(f"{pre}ask,{raw_p},{raw_q}\n")
                st.depth_rows += len(msg.bids) + len(msg.asks)
            else:
                st.deals += len(msg)
                if w is None or current[symbol] is not w or book.version is None:
                    continue  # trades only once the window's book exists
                _, t = writers(symbol, w)
                for deal in msg:
                    px = float(deal.price)
                    side = book.classify(px, last_trade.get(symbol, (px, 0)))
                    last_trade[symbol] = (px, side)
                    st.trade_type_agrees += side == deal.side
                    t.write(
                        f"{EXCHANGE},{symbol},{deal.time_ms * 1000},{local_us},{deal.trade_id},"
                        f"{'buy' if side > 0 else 'sell'},{deal.price},{deal.qty}\n"
                    )
                st.trade_rows += len(msg)
    finally:
        for d, t in files.values():
            d.close()
            t.close()
    return {s: b.stats for s, b in books.items()}


def stats_dict(stats: BookStats) -> dict[str, Any]:
    return asdict(stats)
