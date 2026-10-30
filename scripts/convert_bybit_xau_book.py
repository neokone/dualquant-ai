"""Download Bybit's public XAUUSDT order book archive and keep the best quotes with their sizes.

Bybit publishes one file per day of its perpetual's order book (200 levels: a snapshot, then
deltas; ``quote-saver.bycsi.com/orderbook/linear/XAUUSDT``) and one file of trades
(``public.bybit.com/trading/XAUUSDT``). This script rebuilds the book message by message and
writes every change of the best bid or ask, with sizes, to ``data/external/bybit_xau/top/``
(ignored by git, one .npz per UTC day: ts_ms, bid, bid_qty, ask, ask_qty), plus that day's
trades (ts_ms, size, buy). The raw zip is checked (SHA-256 recorded) and then deleted to save disk.

Run: python scripts/convert_bybit_xau_book.py 2026-08-24 2026-10-23
"""

from __future__ import annotations

import csv
import gzip
import hashlib
import io
import json
import sys
import time
import urllib.request
import zipfile
from datetime import date, timedelta
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
BOOK_URL = "https://quote-saver.bycsi.com/orderbook/linear/XAUUSDT/{d}_XAUUSDT_ob200.data.zip"
TRADES_URL = "https://public.bybit.com/trading/XAUUSDT/XAUUSDT{d}.csv.gz"
OUT = ROOT / "data/external/bybit_xau/top"


def fetch(url: str, attempts: int = 6) -> bytes:
    for attempt in range(attempts):
        try:
            with urllib.request.urlopen(url, timeout=600) as r:  # noqa: S310 (fixed https hosts)
                return r.read()
        except OSError:
            if attempt == attempts - 1:
                raise
            time.sleep(2**attempt)
    raise AssertionError("unreachable")


def best_quotes(lines: io.TextIOBase) -> np.ndarray:
    bids: dict[float, float] = {}
    asks: dict[float, float] = {}
    rows: list[tuple[int, float, float, float, float]] = []
    last: tuple[float, float, float, float] | None = None
    for line in lines:
        msg = json.loads(line)
        data = msg["data"]
        if msg["type"] == "snapshot":
            bids.clear()
            asks.clear()
        for side, book in (("b", bids), ("a", asks)):
            for px, sz in data[side]:
                q = float(sz)
                if q == 0.0:
                    book.pop(float(px), None)
                else:
                    book[float(px)] = q
        if not bids or not asks:
            continue
        bp, ap = max(bids), min(asks)
        top = (bp, bids[bp], ap, asks[ap])
        if top != last and top[0] < top[2]:
            rows.append((int(msg["ts"]), *top))
            last = top
    return np.array(
        rows, dtype=[("ts_ms", "i8"), ("bid", "f8"), ("bid_qty", "f8"), ("ask", "f8"), ("ask_qty", "f8")]
    )


def trades(raw: bytes) -> np.ndarray:
    rows = []
    with gzip.open(io.BytesIO(raw), "rt") as f:
        for r in csv.DictReader(f):
            rows.append((round(float(r["timestamp"]) * 1000), float(r["size"]), r["side"] == "Buy"))
    rows.sort(key=lambda x: x[0])
    return np.array(rows, dtype=[("ts_ms", "i8"), ("size", "f8"), ("buy", "?")])


def day(d: date) -> str:
    path = OUT / f"XAUUSDT_{d:%Y%m%d}.npz"
    if path.exists():
        return "skipped"
    raw = fetch(BOOK_URL.format(d=d.isoformat()))
    with zipfile.ZipFile(io.BytesIO(raw)) as z, z.open(z.namelist()[0]) as f:
        top = best_quotes(io.TextIOWrapper(f, encoding="utf-8"))
    tr_raw = fetch(TRADES_URL.format(d=d.isoformat()))
    tmp = path.with_suffix(".tmp.npz")
    np.savez_compressed(tmp, top=top, trades=trades(tr_raw))
    tmp.rename(path)
    with (OUT / "SHA256SUMS").open("a") as f:
        f.write(f"{hashlib.sha256(raw).hexdigest()}  {d}_XAUUSDT_ob200.data.zip\n")
        f.write(f"{hashlib.sha256(tr_raw).hexdigest()}  XAUUSDT{d}.csv.gz\n")
    return f"{len(top)} quotes"


def main() -> int:
    first, last = (date.fromisoformat(a) for a in sys.argv[1:3])
    OUT.mkdir(parents=True, exist_ok=True)
    d = first
    while d <= last:
        print(d, day(d), flush=True)
        d += timedelta(days=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
