"""Export XAU/USD tick history from a MetaTrader 5 terminal logged in to a DEMO account.

Runs on the Windows machine where the terminal is open (the ``MetaTrader5`` Python package only
works there): ``pip install MetaTrader5`` then ``python export_mt5_ticks.py --days 30``. The
script is standalone (standard library + MetaTrader5 + numpy) so it does not need the project
installed. It only reads quotes: no order function of the package is called, and it refuses to
run on anything but a demo account.

Clock. MT5 returns tick times in the broker's server time written as if it were UTC. The script
estimates that offset from the latest tick against the computer's UTC clock (rounded to 30 min)
and records it; ``dualquant.data.xau_ticks.read_mt5_csv`` converts back to UTC. Run it while the
gold market is open so the latest tick is recent, or pass ``--server-offset-hours``.

Output (one file per UTC-server day, plus a manifest with each file's SHA-256):
  <out>/<company>_<server>/<SYMBOL>_<YYYYMMDD>.csv.gz   time_msc,bid,ask,flags
  <out>/<company>_<server>/manifest.json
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
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

DEMO = 0  # ACCOUNT_TRADE_MODE_DEMO
MAX_FRESH_S = 15 * 60  # latest tick older than this: the market is shut, the offset is unknown


def slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-") or "unknown"


def server_offset_hours(mt5: object, symbol: str) -> float:
    tick = mt5.symbol_info_tick(symbol)  # type: ignore[attr-defined]
    if tick is None:
        raise SystemExit(f"no tick for {symbol}")
    lag = tick.time_msc / 1000 - time.time()  # server clock read as UTC, minus true UTC
    offset = round(lag / 1800) / 2
    if abs(lag - offset * 3600) > MAX_FRESH_S:
        raise SystemExit(
            f"latest {symbol} tick is not recent (lag {lag:.0f} s): run while the market is open "
            "or pass --server-offset-hours"
        )
    return float(offset)


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--symbol", default="XAUUSD")
    p.add_argument("--days", type=int, default=30, help="whole days before today, server time")
    p.add_argument("--out", type=Path, default=Path("xau_mt5"))
    p.add_argument("--server-offset-hours", type=float)
    a = p.parse_args()
    import MetaTrader5 as mt5  # type: ignore[import-not-found]  # Windows-only package

    if not mt5.initialize():
        raise SystemExit(f"MetaTrader 5 terminal not reachable: {mt5.last_error()}")
    try:
        acc = mt5.account_info()
        if acc is None or acc.trade_mode != DEMO:
            raise SystemExit("refused: the terminal must be logged in to a DEMO account")
        if not mt5.symbol_select(a.symbol, True):
            raise SystemExit(f"symbol {a.symbol} not available: {mt5.last_error()}")
        info = mt5.symbol_info(a.symbol)
        offset = a.server_offset_hours
        if offset is None:
            offset = server_offset_hours(mt5, a.symbol)
        out = a.out / f"{slug(acc.company)}_{slug(acc.server)}"
        out.mkdir(parents=True, exist_ok=True)
        today = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        files = {}
        for d in range(a.days, 0, -1):
            day = today - timedelta(days=d)
            ticks = mt5.copy_ticks_range(a.symbol, day, day + timedelta(days=1), mt5.COPY_TICKS_ALL)
            if ticks is None:
                raise SystemExit(f"{day:%Y-%m-%d}: {mt5.last_error()}")
            if len(ticks) == 0:
                continue  # weekend or holiday
            buf = io.StringIO()
            w = csv.writer(buf, lineterminator="\n")
            w.writerow(["time_msc", "bid", "ask", "flags"])
            for row in ticks:
                w.writerow(
                    [
                        int(row["time_msc"]),
                        repr(float(row["bid"])),
                        repr(float(row["ask"])),
                        int(row["flags"]),
                    ]
                )
            name = f"{a.symbol}_{day:%Y%m%d}.csv.gz"
            raw = gzip.compress(buf.getvalue().encode(), mtime=0)
            (out / name).write_bytes(raw)
            files[name] = {"ticks": len(ticks), "sha256": hashlib.sha256(raw).hexdigest()}
            print(name, len(ticks), flush=True)
        manifest = {
            "provider": "MetaTrader 5 terminal",
            "company": acc.company,
            "server": acc.server,
            "account": "demo",
            "symbol": a.symbol,
            "digits": info.digits,
            "point": info.point,
            "contract_size": info.trade_contract_size,
            "server_offset_hours": offset,
            "offset_source": "argument" if a.server_offset_hours is not None else "latest tick vs UTC clock",
            "exported_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "tool": "scripts/export_mt5_ticks.py",
            "files": files,
        }
        (out / "manifest.json").write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8")
        print("written", out, "days with ticks:", len(files))
    finally:
        mt5.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
