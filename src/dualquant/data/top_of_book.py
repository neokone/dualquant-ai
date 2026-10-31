"""Best bid and offer with displayed sizes, on the receipt clock, from the Tokyo recordings.

Input of H-XRP_ZEROFEE_TAKER_LEAD_MEXC: the three recorders of the Tokyo server
(``scripts/record_{mexc,binance,okx}_spot.py``) write raw frames with the local receipt time of
one host (chrony), so their quotes can be compared on that clock without any offset.

  * MEXC Spot: the book is rebuilt by version (``dualquant.data.mexc_spot.Book``); after each
    applied diff the best levels are kept. While the book is out of sync (gap, waiting for a
    bridging snapshot) one NaN row marks the hole, so an as-of lookup never reads a stale quote.
  * Binance Spot: every ``<sym>@bookTicker`` push (``b``, ``B``, ``a``, ``A``, update id ``u``).
  * OKX Spot: every ``bbo-tbt`` push (first level of ``bids`` and ``asks``, ``seqId``).

Crossed or empty quotes are dropped and counted; update ids that go backwards are counted.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from dualquant.data.mexc_spot import Book, DepthDiff, decode_push, iter_frames, load_snapshots


@dataclass
class Quotes:
    t: list[int] = field(default_factory=list)
    bid: list[float] = field(default_factory=list)
    bid_qty: list[float] = field(default_factory=list)
    ask: list[float] = field(default_factory=list)
    ask_qty: list[float] = field(default_factory=list)
    dropped: int = 0
    backwards: int = 0
    unsynced_marks: int = 0

    def add(self, t: int, bid: float, bq: float, ask: float, aq: float) -> None:
        if not (0 < bid < ask and bq > 0 and aq > 0):
            self.dropped += 1
            return
        self.t.append(t)
        self.bid.append(bid)
        self.bid_qty.append(bq)
        self.ask.append(ask)
        self.ask_qty.append(aq)

    def mark_unsynced(self, t: int) -> None:
        if self.t and math.isnan(self.bid[-1]):
            return
        self.unsynced_marks += 1
        self.t.append(t)
        for col in (self.bid, self.bid_qty, self.ask, self.ask_qty):
            col.append(math.nan)

    def arrays(self) -> dict[str, np.ndarray]:
        out = {
            "t": np.asarray(self.t, dtype=np.int64),
            "bid": np.asarray(self.bid, dtype=np.float64),
            "bid_qty": np.asarray(self.bid_qty, dtype=np.float64),
            "ask": np.asarray(self.ask, dtype=np.float64),
            "ask_qty": np.asarray(self.ask_qty, dtype=np.float64),
        }
        order = np.argsort(out["t"], kind="stable")
        return {k: v[order] for k, v in out.items()}


def mexc_quotes(frames: Path, snapshots: Path, symbol: str) -> Quotes:
    book = Book(symbol, load_snapshots(snapshots).get(symbol, []))
    q = Quotes()
    for recv, kind, payload in iter_frames(frames):
        if kind != 0:
            continue
        msg = decode_push(payload)
        if not isinstance(msg, DepthDiff) or msg.symbol != symbol:
            continue
        if not book.apply(msg):
            if book.version is None:
                q.mark_unsynced(recv)
            continue
        if not book.bids or not book.asks:
            q.mark_unsynced(recv)
            continue
        bb, ba = book.best_bid, book.best_ask
        q.add(recv, bb, float(book.bids[bb][1]), ba, float(book.asks[ba][1]))
    return q


def binance_quotes(frames: Path, symbol: str) -> Quotes:
    """``symbol`` as Binance prints it in ``s`` (``XRPUSDT``)."""
    stream = f"{symbol.lower()}@bookTicker"
    q = Quotes()
    last_u = -1
    for recv, kind, payload in iter_frames(frames):
        if kind != 1 or not payload.startswith(b"{"):
            continue
        msg = json.loads(payload)
        if msg.get("stream") != stream:
            continue
        d = msg["data"]
        u = int(d.get("u", -1))
        if 0 <= u < last_u:
            q.backwards += 1
        last_u = max(last_u, u)
        q.add(recv, float(d["b"]), float(d["B"]), float(d["a"]), float(d["A"]))
    return q


def okx_quotes(frames: Path, inst: str) -> Quotes:
    """``inst`` as OKX names it (``XRP-USDT``)."""
    q = Quotes()
    last_seq = -1
    for recv, kind, payload in iter_frames(frames):
        if kind != 1 or not payload.startswith(b"{"):
            continue
        msg = json.loads(payload)
        arg = msg.get("arg", {})
        if arg.get("channel") != "bbo-tbt" or arg.get("instId") != inst or "data" not in msg:
            continue
        for row in msg["data"]:
            seq = int(row.get("seqId", -1))
            if 0 <= seq < last_seq:
                q.backwards += 1
            last_seq = max(last_seq, seq)
            if not row.get("bids") or not row.get("asks"):
                q.dropped += 1
                continue
            b, a = row["bids"][0], row["asks"][0]
            q.add(recv, float(b[0]), float(b[1]), float(a[0]), float(a[1]))
    return q
