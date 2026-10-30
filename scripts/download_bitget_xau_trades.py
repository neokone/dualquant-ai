"""Download Bitget XAUUSDT perpetual trades (price, size, aggressor side) for H-XAU_BITGET_FLOW_LEAD.

Bitget's public ``/api/v2/mix/market/fills-history`` serves the last 90 days, at most 1000
trades per call; a window that returns 1000 trades is split in two until every window is
complete. Public market data only, no key. One gzip CSV per UTC day under
``data/external/bitget_xau/trades/`` (ignored by git), resumable: a finished day is skipped.

Run: python scripts/download_bitget_xau_trades.py 2026-08-24 2026-10-23
"""

from __future__ import annotations

import gzip
import json
import sys
import time
import urllib.parse
import urllib.request
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
URL = "https://api.bitget.com/api/v2/mix/market/fills-history"
OUT = ROOT / "data/external/bitget_xau/trades"
MIN_INTERVAL_S = 0.12  # Bitget allows 10 market-data calls per second per IP


class Client:
    def __init__(self) -> None:
        self.last = 0.0

    def fills(self, start_ms: int, end_ms: int) -> list[dict[str, str]]:
        q = urllib.parse.urlencode(
            {
                "symbol": "XAUUSDT",
                "productType": "USDT-FUTURES",
                "limit": 1000,
                "startTime": start_ms,
                "endTime": end_ms,
            }
        )
        for attempt in range(6):
            wait = self.last + MIN_INTERVAL_S - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            self.last = time.monotonic()
            try:
                with urllib.request.urlopen(f"{URL}?{q}", timeout=20) as r:  # noqa: S310 (fixed https host)
                    body = json.load(r)
            except OSError:
                time.sleep(2**attempt)
                continue
            if body.get("code") == "00000":
                return body["data"] or []
            if body.get("code") == "429":
                time.sleep(2**attempt)
                continue
            raise RuntimeError(f"bitget {body.get('code')}: {body.get('msg')}")
        raise RuntimeError(f"bitget unreachable for {start_ms}-{end_ms}")

    def window(self, start_ms: int, end_ms: int) -> list[dict[str, str]]:
        rows = self.fills(start_ms, end_ms)
        if len(rows) < 1000:
            return rows
        if end_ms - start_ms <= 1:
            raise RuntimeError(f"more than 1000 trades in one millisecond at {start_ms}")
        mid = (start_ms + end_ms) // 2
        return self.window(start_ms, mid) + self.window(mid + 1, end_ms)


def day(client: Client, d: date) -> int:
    path = OUT / f"XAUUSDT_{d:%Y%m%d}.csv.gz"
    if path.exists():
        return -1
    t0 = int(datetime(d.year, d.month, d.day, tzinfo=UTC).timestamp() * 1000)
    seen: dict[str, tuple[int, str, str, str]] = {}
    for h in range(24):
        for r in client.window(t0 + h * 3_600_000, t0 + (h + 1) * 3_600_000 - 1):
            seen[r["tradeId"]] = (int(r["ts"]), r["price"], r["size"], r["side"].lower())
    rows = sorted(seen.items(), key=lambda kv: (kv[1][0], kv[0]))
    tmp = path.with_suffix(".tmp")
    with gzip.open(tmp, "wt") as f:
        f.write("ts_ms,trade_id,price,size,side\n")
        for tid, (ts, px, sz, side) in rows:
            f.write(f"{ts},{tid},{px},{sz},{side}\n")
    tmp.rename(path)
    return len(rows)


def main() -> int:
    first, last = (date.fromisoformat(a) for a in sys.argv[1:3])
    OUT.mkdir(parents=True, exist_ok=True)
    client = Client()
    d = first
    while d <= last:
        n = day(client, d)
        print(d, "skipped" if n < 0 else n, flush=True)
        d += timedelta(days=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
