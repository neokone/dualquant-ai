"""OKX Spot best bid/offer from a ``scripts/record_okx_spot.py`` recording: the lead-venue mid
of H-MM_LEADLAG_OKX.

Each ``bbo-tbt`` push carries the best ask and bid (price, size, ...), the venue's ``ts`` in
milliseconds and a ``seqId``. ``read_bbo`` keeps, per instrument, every push with its local
receipt time; it drops crossed or empty quotes and counts sequence numbers that go backwards
(never silently). ``lead_series`` gives the (time, mid) arrays a backtest reads causally: either
the receipt time on this host, or the venue time plus a fixed delay (a client hosted next to
OKX, same convention as the MEXC ``colo`` feed).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from dualquant.data.mexc_spot import iter_frames


@dataclass
class BboSeries:
    recv_ns: list[int] = field(default_factory=list)
    ts_ms: list[int] = field(default_factory=list)
    bid: list[float] = field(default_factory=list)
    ask: list[float] = field(default_factory=list)
    dropped: int = 0
    seq_backwards: int = 0
    last_seq: int = -1


def read_bbo(frames: Path) -> dict[str, BboSeries]:
    """Instrument (``BTC-USDT``) -> its pushes in receipt order."""
    out: dict[str, BboSeries] = {}
    for recv, kind, payload in iter_frames(frames):
        if kind != 1 or not payload.startswith(b"{"):
            continue  # "pong" replies
        msg = json.loads(payload)
        arg = msg.get("arg", {})
        if arg.get("channel") != "bbo-tbt" or "data" not in msg:
            continue
        series = out.setdefault(arg["instId"], BboSeries())
        for row in msg["data"]:
            seq = int(row.get("seqId", -1))
            if 0 <= seq < series.last_seq:
                series.seq_backwards += 1
            series.last_seq = max(series.last_seq, seq)
            if not row.get("bids") or not row.get("asks"):
                series.dropped += 1
                continue
            bid, ask = float(row["bids"][0][0]), float(row["asks"][0][0])
            if not 0 < bid < ask:
                series.dropped += 1
                continue
            series.recv_ns.append(recv)
            series.ts_ms.append(int(row["ts"]))
            series.bid.append(bid)
            series.ask.append(ask)
    return out


def lead_series(series: BboSeries, venue_delay_ns: int | None = None) -> tuple[np.ndarray, np.ndarray]:
    """(times in ns, mids), sorted by time: receipt times, or venue time + ``venue_delay_ns``."""
    if venue_delay_ns is None:
        t = np.asarray(series.recv_ns, dtype=np.int64)
    else:
        t = np.asarray(series.ts_ms, dtype=np.int64) * 1_000_000 + venue_delay_ns
    mid = (np.asarray(series.bid) + np.asarray(series.ask)) / 2
    order = np.argsort(t, kind="stable")
    return t[order], mid[order]
