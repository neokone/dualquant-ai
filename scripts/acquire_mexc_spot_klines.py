"""Snapshot MEXC Spot hourly klines (public ``/api/v3/klines``) for H-FUNDING_CARRY.

The carry holds spot against the perpetual, so the spot leg needs its own prices over the period
covered by the published funding (from 2025-04-30). Bars are fetched in windows of 500 hours
with explicit start and end times (the endpoint serves at most 500 per call), checked for gaps and written as immutable snapshots in
``data/raw/mexc`` (``<BASE>_USDT_SPOT_Min60_<first>_<last>``).

Run: poetry run python -I scripts/acquire_mexc_spot_klines.py
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dualquant.data.snapshots import write_snapshot  # noqa: E402

URL = "https://api.mexc.com/api/v3/klines?symbol={s}&interval=60m&limit=1000&startTime={a}&endTime={b}"
HOUR_MS = 3_600_000
WINDOW_H = 500  # the endpoint returns at most 500 bars per call, whatever the limit
BASES = ("BTC", "ETH", "SOL", "XRP", "DOGE", "AVAX", "NEAR", "AAVE", "ZEC")


def fetch(symbol: str, start_ms: int, end_ms: int) -> pd.DataFrame:
    rows: list[list[object]] = []
    a = start_ms
    while a < end_ms:
        b = min(a + WINDOW_H * HOUR_MS - 1, end_ms)
        url = URL.format(s=symbol, a=a, b=b)
        req = urllib.request.Request(url, headers={"User-Agent": "dualquant-research/1.0"})  # noqa: S310
        with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310 (fixed https base)
            rows += json.loads(resp.read())
        a = b + 1
        time.sleep(0.2)
    cols = ["open_time", "open", "high", "low", "close", "volume", "close_time", "amount_quote"]
    frame = pd.DataFrame(rows, columns=cols).drop_duplicates("open_time").sort_values("open_time")
    frame.index = pd.to_datetime(frame.pop("open_time"), unit="ms", utc=True).rename("bar_open_time")
    frame = frame.drop(columns="close_time").astype(float)
    expected = pd.date_range(frame.index[0], frame.index[-1], freq="1h", tz="UTC")
    missing = expected.difference(frame.index)
    frame.attrs.update({"provider": "MEXC", "symbol": symbol, "market": "spot", "synthetic": False})
    frame.attrs["missing_hours"] = len(missing)
    if len(missing) > 24:
        raise SystemExit(f"{symbol}: {len(missing)} hours missing, first {missing[:3].tolist()}")
    return frame


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--start", default="2025-04-29T00:00:00Z")
    p.add_argument("--end", default="2026-10-22T23:00:00Z")
    p.add_argument("--out", type=Path, default=ROOT / "data/raw/mexc")
    a = p.parse_args()
    start = int(pd.Timestamp(a.start).timestamp() * 1000)
    end = int(pd.Timestamp(a.end).timestamp() * 1000)
    for base in BASES:
        frame = fetch(f"{base}USDT", start, end)
        name = f"{base}_USDT_SPOT_Min60_{frame.index[0]:%Y%m%dT%H%M}_{frame.index[-1]:%Y%m%dT%H%M}"
        meta = {
            "provider": "MEXC",
            "tool": "scripts/acquire_mexc_spot_klines.py",
            "retrieved_at": datetime.now(UTC).isoformat(timespec="seconds"),
        }
        print(write_snapshot(frame, a.out, name, meta), len(frame), "missing", frame.attrs["missing_hours"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
