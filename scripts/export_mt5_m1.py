"""Export one-minute bars (with their spread) from a MetaTrader 5 terminal logged in to a DEMO
account: the long history that confirms H-XAU_REAL_DIRECTIONAL outside its 9 weeks of ticks.

Runs on the Windows machine where the terminal is open, like ``export_mt5_ticks.py``:
``python export_mt5_m1.py --start 2020-01-01 --end 2026-08-24``. Standalone (standard library +
MetaTrader5); it only reads history, calls no order function and refuses a non-demo account.

MT5 stamps bars in the broker's server time written as UTC: the bars are stored as returned
(``time`` in server seconds) and the replay converts them, checking the daily break. ``spread``
is the bar's spread in points, as the terminal reports it.

Output (one file per calendar month, plus a manifest with each file's SHA-256):
  <out>/<company>_<server>/<SYMBOL>_M1_<YYYYMM>.csv.gz   time,open,high,low,close,tick_volume,spread
  <out>/<company>_<server>/manifest_m1.json
The data belongs to the broker and to the account holder: keep it for this research only.
"""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import io
import json
import re
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

DEMO = 0  # ACCOUNT_TRADE_MODE_DEMO


def slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-") or "unknown"


def months(start: datetime, end: datetime) -> list[tuple[datetime, datetime]]:
    out = []
    y, m = start.year, start.month
    while datetime(y, m, 1, tzinfo=UTC) < end:
        ny, nm = (y + 1, 1) if m == 12 else (y, m + 1)
        out.append((max(start, datetime(y, m, 1, tzinfo=UTC)), min(end, datetime(ny, nm, 1, tzinfo=UTC))))
        y, m = ny, nm
    return out


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--symbol", default="XAUUSD")
    p.add_argument("--start", default="2020-01-01")
    p.add_argument("--end", default="2026-08-24", help="exclusive; the tick test starts 2026-08-25")
    p.add_argument("--out", type=Path, default=Path("xau_mt5"))
    a = p.parse_args()
    import MetaTrader5 as mt5  # type: ignore[import-not-found]  # Windows-only package

    start = datetime.fromisoformat(a.start).replace(tzinfo=UTC)
    end = datetime.fromisoformat(a.end).replace(tzinfo=UTC)
    if not mt5.initialize():
        raise SystemExit(f"MetaTrader 5 terminal not reachable: {mt5.last_error()}")
    try:
        acc = mt5.account_info()
        if acc is None or acc.trade_mode != DEMO:
            raise SystemExit("refused: the terminal must be logged in to a DEMO account")
        if not mt5.symbol_select(a.symbol, True):
            raise SystemExit(f"symbol {a.symbol} not available: {mt5.last_error()}")
        info = mt5.symbol_info(a.symbol)
        out = a.out / f"{slug(acc.company)}_{slug(acc.server)}"
        out.mkdir(parents=True, exist_ok=True)
        files = {}
        for lo, hi in months(start, end):
            # the end of copy_rates_range is inclusive: stop one second before the next month
            rates = mt5.copy_rates_range(a.symbol, mt5.TIMEFRAME_M1, lo, hi - timedelta(seconds=1))
            if rates is None:
                raise SystemExit(f"{lo:%Y-%m}: {mt5.last_error()}")
            if len(rates) == 0:
                print(f"{lo:%Y-%m}: no bars on this server", flush=True)
                continue
            buf = io.StringIO()
            w = csv.writer(buf, lineterminator="\n")
            w.writerow(["time", "open", "high", "low", "close", "tick_volume", "spread"])
            for r in rates:
                w.writerow(
                    [
                        int(r["time"]),
                        repr(float(r["open"])),
                        repr(float(r["high"])),
                        repr(float(r["low"])),
                        repr(float(r["close"])),
                        int(r["tick_volume"]),
                        int(r["spread"]),
                    ]
                )
            name = f"{a.symbol}_M1_{lo:%Y%m}.csv.gz"
            raw = gzip.compress(buf.getvalue().encode(), mtime=0)
            (out / name).write_bytes(raw)
            files[name] = {"bars": len(rates), "sha256": hashlib.sha256(raw).hexdigest()}
            print(name, len(rates), flush=True)
        manifest = {
            "provider": "MetaTrader 5 terminal",
            "company": acc.company,
            "server": acc.server,
            "account": "demo",
            "symbol": a.symbol,
            "timeframe": "M1",
            "digits": info.digits,
            "point": info.point,
            "contract_size": info.trade_contract_size,
            "time": "server seconds written as UTC",
            "exported_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "tool": "scripts/export_mt5_m1.py",
            "files": files,
        }
        (out / "manifest_m1.json").write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8")
        print("written", out, "months:", len(files))
    finally:
        mt5.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
