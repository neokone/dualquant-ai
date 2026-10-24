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


def _offset_from(mt5: object, symbol: str) -> float | None:
    tick = mt5.symbol_info_tick(symbol)  # type: ignore[attr-defined]
    if tick is None or not tick.time_msc:
        return None
    lag = tick.time_msc / 1000 - time.time()  # server clock read as UTC, minus true UTC
    offset = round(lag / 1800) / 2
    return float(offset) if abs(lag - offset * 3600) <= MAX_FRESH_S else None


def server_offset_hours(mt5: object, symbol: str) -> tuple[float, str]:
    """The offset is one per server: when ``symbol`` is shut (gold at the weekend), any symbol of
    the same server quoting right now (crypto CFDs trade on Saturdays) gives it."""
    offset = _offset_from(mt5, symbol)
    if offset is not None:
        return offset, symbol
    for info in mt5.symbols_get() or ():  # type: ignore[attr-defined]
        mt5.symbol_select(info.name, True)  # type: ignore[attr-defined]
        offset = _offset_from(mt5, info.name)
        if offset is not None:
            return offset, str(info.name)
    raise SystemExit(
        f"no symbol of this server has a tick from the last {MAX_FRESH_S // 60} min: "
        "pass --server-offset-hours"
    )


def connect(mt5: object, terminal: str | None) -> None:
    """Attach to the open terminal, or start ``terminal`` and log in from the environment."""
    if not terminal:
        if not mt5.initialize():  # type: ignore[attr-defined]
            raise SystemExit(f"MetaTrader 5 terminal not reachable: {mt5.last_error()}")  # type: ignore[attr-defined]
        return
    import os

    from mt5_demo_limit_probe import start_terminal  # same folder: scripts/

    login = "".join(c for c in os.environ.get("MT5_DEMO_LOGIN", "") if c.isdigit())
    password = os.environ.get("MT5_DEMO_PASSWORD", "")
    server = os.environ.get("MT5_DEMO_SERVER", "")
    if not (login and password and server):
        raise SystemExit("missing MT5_DEMO_LOGIN, MT5_DEMO_PASSWORD or MT5_DEMO_SERVER")
    if not start_terminal(mt5, terminal, int(login), password, server):
        raise SystemExit(f"login refused: {mt5.last_error()}")  # type: ignore[attr-defined]


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--symbol", default="XAUUSD")
    p.add_argument("--days", type=int, default=30, help="whole days before today, server time")
    p.add_argument("--out", type=Path, default=Path("xau_mt5"))
    p.add_argument("--server-offset-hours", type=float)
    p.add_argument(
        "--terminal",
        help="start this terminal64.exe and log in from env MT5_DEMO_LOGIN/PASSWORD/SERVER "
        "(unattended runs); without it the script attaches to the terminal already open",
    )
    a = p.parse_args()
    import MetaTrader5 as mt5  # type: ignore[import-not-found]  # Windows-only package

    connect(mt5, a.terminal)
    try:
        acc = mt5.account_info()
        if acc is None or acc.trade_mode != DEMO:
            raise SystemExit("refused: the terminal must be logged in to a DEMO account")
        if not mt5.symbol_select(a.symbol, True):
            names = [str(x.name) for x in mt5.symbols_get() or ()]
            near = [n for n in names if "XAU" in n.upper() or "GOLD" in n.upper()]
            raise SystemExit(f"symbol {a.symbol} not available ({mt5.last_error()}); on this server: {near}")
        info = mt5.symbol_info(a.symbol)
        offset, offset_symbol = a.server_offset_hours, None
        if offset is None:
            offset, offset_symbol = server_offset_hours(mt5, a.symbol)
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
            "offset_source": "argument"
            if offset_symbol is None
            else f"latest {offset_symbol} tick vs UTC clock",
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
