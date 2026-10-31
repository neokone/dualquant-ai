"""Download Binance USDⓈ-M daily bookTicker and aggTrades archives and reduce them to a 1-second
grid for H-BINANCE_SMALLCAP_TAKER_3S.

For each second g of a UTC day (decision time, end of the second) the output holds the best
quotes and sizes in force at g, the quotes in force at g + LATENCY (taker entry) and at
g + 3 s + LATENCY (taker exit), and the trades of (g - 1 s, g]: taker buy and sell volume,
signed trade count, buy and sell VWAP. Rows of the archive are not in time order, so each day is
sorted by transaction time before the as-of lookups. Output (ignored by git):
``data/external/binance_um/<SYMBOL>/<day>.npz``; SHA-256 of each archive in ``SHA256SUMS``.

Run: <hftbacktest venv>/bin/python -I scripts/convert_binance_um_1s.py ETCUSDT 2023-12-01 2024-03-31
"""

from __future__ import annotations

import hashlib
import io
import sys
import time
import urllib.request
import zipfile
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import polars as pl

ROOT = Path(__file__).resolve().parents[1]
BASE = "https://data.binance.vision/data/futures/um/daily"
LATENCY_MS = 20
HOLD_MS = 3_000
DAY_MS = 86_400_000


def fetch(url: str, attempts: int = 6) -> bytes:
    for attempt in range(attempts):
        try:
            with urllib.request.urlopen(url, timeout=600) as r:  # noqa: S310 (fixed https host)
                return r.read()
        except OSError:
            if attempt == attempts - 1:
                raise
            time.sleep(2**attempt)
    raise AssertionError("unreachable")


def read_zip_csv(raw: bytes, columns: list[str]) -> pl.DataFrame:
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        data = z.read(z.namelist()[0])
    # some archives have a header row, older ones do not
    has_header = data[:1].isalpha()
    return pl.read_csv(io.BytesIO(data), has_header=has_header, new_columns=columns)


def at(times: np.ndarray, x: np.ndarray) -> np.ndarray:
    """Index of the last row with time <= x (-1 before the first)."""
    return np.searchsorted(times, x, side="right") - 1


def convert_day(symbol: str, d: date, sums: list[str]) -> dict[str, np.ndarray]:
    stem = f"{symbol}-{{kind}}-{d.isoformat()}.zip"
    raw_q = fetch(f"{BASE}/bookTicker/{symbol}/" + stem.format(kind="bookTicker"))
    raw_t = fetch(f"{BASE}/aggTrades/{symbol}/" + stem.format(kind="aggTrades"))
    for raw, kind in ((raw_q, "bookTicker"), (raw_t, "aggTrades")):
        sums.append(f"{hashlib.sha256(raw).hexdigest()}  {stem.format(kind=kind)}")
    q = read_zip_csv(
        raw_q, ["update_id", "bid", "bid_qty", "ask", "ask_qty", "transaction_time", "event_time"]
    ).sort(["transaction_time", "update_id"])
    t = read_zip_csv(
        raw_t, ["id", "price", "qty", "first_id", "last_id", "transact_time", "is_buyer_maker"]
    ).sort("transact_time")
    qt = q["transaction_time"].to_numpy()
    bid, ask = q["bid"].to_numpy(), q["ask"].to_numpy()
    bq, aq = q["bid_qty"].to_numpy(), q["ask_qty"].to_numpy()
    start = int(date_ms(d))
    g = np.arange(start + 1_000, start + DAY_MS - HOLD_MS - 1_000, 1_000, dtype=np.int64)
    i0, ie, ix = at(qt, g), at(qt, g + LATENCY_MS), at(qt, g + HOLD_MS + LATENCY_MS)
    ok = i0 >= 0
    g, i0, ie, ix = g[ok], i0[ok], ie[ok], ix[ok]

    tt = t["transact_time"].to_numpy()
    px, qty = t["price"].to_numpy(), t["qty"].to_numpy()
    buy = ~t["is_buyer_maker"].cast(pl.Boolean).to_numpy()
    sec = (tt - 1) // 1_000 * 1_000 + 1_000  # trade at time x belongs to the second ending at ceil(x)
    k = np.searchsorted(g, sec)
    inside = (k < len(g)) & (g[np.minimum(k, len(g) - 1)] == sec)
    k = k[inside]
    agg = {name: np.zeros(len(g)) for name in ("buy_vol", "sell_vol", "buy_val", "sell_val", "n_signed")}
    b, s = buy[inside], ~buy[inside]
    np.add.at(agg["buy_vol"], k[b], qty[inside][b])
    np.add.at(agg["sell_vol"], k[s], qty[inside][s])
    np.add.at(agg["buy_val"], k[b], (px * qty)[inside][b])
    np.add.at(agg["sell_val"], k[s], (px * qty)[inside][s])
    np.add.at(agg["n_signed"], k, np.where(b, 1.0, -1.0))
    return {
        "t_ms": g,
        "bid": bid[i0],
        "ask": ask[i0],
        "bid_qty": bq[i0],
        "ask_qty": aq[i0],
        "quote_age_ms": (g - qt[i0]).astype(np.int64),
        "entry_bid": bid[ie],
        "entry_ask": ask[ie],
        "exit_bid": bid[ix],
        "exit_ask": ask[ix],
        **agg,
    }


def date_ms(d: date) -> int:
    return (d - date(1970, 1, 1)).days * DAY_MS


def main() -> int:
    symbol, first, last = sys.argv[1], date.fromisoformat(sys.argv[2]), date.fromisoformat(sys.argv[3])
    out = ROOT / "data/external/binance_um" / symbol
    out.mkdir(parents=True, exist_ok=True)
    d = first
    while d <= last:
        path = out / f"{d.isoformat()}.npz"
        if not path.exists():
            sums: list[str] = []
            arrays = convert_day(symbol, d, sums)
            tmp = path.with_suffix(".tmp.npz")
            np.savez_compressed(tmp, **arrays)
            tmp.rename(path)
            with (out / "SHA256SUMS").open("a") as f:
                f.write("\n".join(sums) + "\n")
            print(symbol, d, len(arrays["t_ms"]), "seconds", flush=True)
        d += timedelta(days=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
