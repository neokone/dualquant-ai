"""Measure how a MetaTrader 5 DEMO server fills passive limit orders on XAUUSD.

Why: the gold market-making replay (docs/research/MM_AS_OFI_XAU_ECN.md, H-MM_XAU_TICKMILL) fills a
limit order when the broker quote crosses it (a buy when the ask falls to its price). This probe
checks that rule against the broker's own demo matching: when the fill happens relative to the
first crossing quote the terminal saw, at what price, with what commission, and what the mid does
1, 10 and 60 s later. It cannot make the strategy profitable; it tells whether the replay's fill
rule is right.

Protocol, fixed before the first run: ``--rounds`` rounds (default 20, at most 40), alternating
buy and sell. Each round places one limit order at the minimum volume on the near side of the book
(a buy at the bid, a sell at the ask, moved away by the broker's minimum stop distance when there
is one), records every quote for up to ``--wait`` seconds (default 60), cancels it if it is still
working, and closes any resulting position at market at once, after recording the markouts.

Safety, checked before any order: the terminal must be logged in to a DEMO account
(``trade_mode == ACCOUNT_TRADE_MODE_DEMO``), the volume is the symbol's minimum, every order carries
this script's magic number, and on exit (success or failure) every order and position with that
magic number is removed or closed. The report holds no account number, password or server name.

Standalone: standard library + ``MetaTrader5`` (Windows only).
    python mt5_demo_limit_probe.py --terminal <terminal64.exe> --out probe   (env: MT5_DEMO_LOGIN,
    MT5_DEMO_PASSWORD, MT5_DEMO_SERVER)
    python mt5_demo_limit_probe.py --terminal <terminal64.exe> --out probe --attach
        (no secret: attaches to the terminal already open and logged in by the operator; the
        DEMO check below still refuses any other account before the first order)
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

MAGIC = 26102401
COMMENT = "dq-limit-probe"
MAX_ROUNDS = 40
MARKOUTS_S = (1, 10, 60)
POLL_S = 0.05
STARTUP_WAIT_S = 90
QUIET_LIMIT_S = 60  # no new quote within this: the gold market is closed, nothing is sent


def start_terminal(mt5: Any, terminal: str, login: int, password: str, server: str) -> bool:
    """A fresh terminal is started portable with a startup file (``initialize(login=...)`` on a
    new install times out), then the library attaches. The file is deleted at once."""
    d = tempfile.mkdtemp(prefix="dqmt5_")
    ini = os.path.join(d, "start.ini")
    try:
        with open(ini, "w", encoding="utf-16") as fh:  # MT5 reads .ini files as UTF-16
            fh.write(
                f"[Common]\nLogin={login}\nPassword={password}\nServer={server}\nKeepPrivate=0\n"
                "NewsEnable=0\nCertInstall=0\n[Experts]\nAllowLiveTrading=1\nAllowDllImport=0\nEnabled=1\n"
            )
        subprocess.Popen([terminal, "/portable", "/config:" + ini])  # noqa: S603 (path from the operator)
        time.sleep(STARTUP_WAIT_S)
        ok = mt5.initialize(path=terminal, portable=True, timeout=180000)
        if ok and mt5.account_info() is None:
            ok = mt5.login(login, password=password, server=server, timeout=120000)
        return bool(ok and mt5.account_info() is not None)
    finally:
        shutil.rmtree(d, ignore_errors=True)


def market_moving(mt5: Any, symbol: str) -> bool:
    """True when a new quote arrives within ``QUIET_LIMIT_S`` (server clocks are not UTC)."""
    first = mt5.symbol_info_tick(symbol)
    deadline = time.monotonic() + QUIET_LIMIT_S
    while time.monotonic() < deadline:
        time.sleep(0.5)
        t = mt5.symbol_info_tick(symbol)
        if first is not None and t is not None and t.time_msc != first.time_msc:
            return True
    return False


def filling(mt5: Any, info: Any) -> int:
    # SYMBOL_FILLING_FOK = 1, SYMBOL_FILLING_IOC = 2 (bit flags of symbol_info.filling_mode)
    if info.filling_mode & 1:
        return int(mt5.ORDER_FILLING_FOK)
    if info.filling_mode & 2:
        return int(mt5.ORDER_FILLING_IOC)
    return int(mt5.ORDER_FILLING_RETURN)


def cleanup(mt5: Any, symbol: str, info: Any) -> list[str]:
    """Remove this script's working orders and close its positions; returns what was done."""
    done = []
    for o in mt5.orders_get(symbol=symbol) or ():
        if o.magic == MAGIC:
            r = mt5.order_send({"action": mt5.TRADE_ACTION_REMOVE, "order": o.ticket})
            done.append(f"remove {o.ticket}: {getattr(r, 'retcode', None)}")
    for p in mt5.positions_get(symbol=symbol) or ():
        if p.magic == MAGIC:
            done.append(close(mt5, symbol, info, p)["result"])
    return done


def close(mt5: Any, symbol: str, info: Any, pos: Any) -> dict[str, Any]:
    tick = mt5.symbol_info_tick(symbol)
    is_buy = pos.type == mt5.POSITION_TYPE_BUY
    req = {
        "action": mt5.TRADE_ACTION_DEAL,
        "position": pos.ticket,
        "symbol": symbol,
        "volume": pos.volume,
        "type": mt5.ORDER_TYPE_SELL if is_buy else mt5.ORDER_TYPE_BUY,
        "price": tick.bid if is_buy else tick.ask,
        "deviation": 50,
        "magic": MAGIC,
        "comment": COMMENT,
        "type_filling": filling(mt5, info),
    }
    r = mt5.order_send(req)
    return {
        "result": f"close {pos.ticket}: {getattr(r, 'retcode', None)}",
        "price": getattr(r, "price", None),
    }


# Brokers stamp deals in SERVER time (Dukascopy demo: UTC+3), and history_deals_get compares
# against those stamps: a [since, now] window in UTC missed every fill of the 2026-10-29 probe.
# The window is widened by a day on each side; the order ticket does the actual selection.
HISTORY_SLACK = timedelta(days=1)


def deals_of(mt5: Any, order: int, since: datetime) -> list[Any]:
    deals = mt5.history_deals_get(since - HISTORY_SLACK, datetime.now(UTC) + HISTORY_SLACK)
    return [d for d in (deals or ()) if d.order == order]


def one_round(mt5: Any, symbol: str, info: Any, side: str, wait_s: float) -> dict[str, Any]:  # noqa: PLR0912, PLR0915
    tick = mt5.symbol_info_tick(symbol)
    point, stops = info.point, info.trade_stops_level * info.point
    if side == "buy":
        price = round(min(tick.bid, tick.ask - stops), info.digits)
        kind = mt5.ORDER_TYPE_BUY_LIMIT
    else:
        price = round(max(tick.ask, tick.bid + stops), info.digits)
        kind = mt5.ORDER_TYPE_SELL_LIMIT
    since = datetime.now(UTC)
    req = {
        "action": mt5.TRADE_ACTION_PENDING,
        "symbol": symbol,
        "volume": info.volume_min,
        "type": kind,
        "price": price,
        "magic": MAGIC,
        "comment": COMMENT,
        "type_time": mt5.ORDER_TIME_GTC,
        "type_filling": mt5.ORDER_FILLING_RETURN,
    }
    sent_ms = tick.time_msc
    r = mt5.order_send(req)
    out: dict[str, Any] = {
        "side": side,
        "limit": price,
        "bid_at_send": tick.bid,
        "ask_at_send": tick.ask,
        "quote_ms_at_send": sent_ms,
        "stops_level_points": info.trade_stops_level,
        "retcode": getattr(r, "retcode", None),
        "comment": getattr(r, "comment", None),
    }
    if r is None or r.retcode != mt5.TRADE_RETCODE_DONE:
        out["status"] = "rejected"
        return out
    ticket = r.order
    quotes: list[tuple[int, float, float]] = []
    deadline = time.monotonic() + wait_s
    filled = None
    while time.monotonic() < deadline:
        t = mt5.symbol_info_tick(symbol)
        if t is not None and (not quotes or t.time_msc != quotes[-1][0]):
            quotes.append((int(t.time_msc), float(t.bid), float(t.ask)))
        if not mt5.orders_get(ticket=ticket):
            got = deals_of(mt5, ticket, since)
            if got:
                filled = got[0]
                break
        time.sleep(POLL_S)
    crossing = next(
        (q for q in quotes if (q[2] <= price if side == "buy" else q[1] >= price)),
        None,
    )
    out["first_cross_ms"] = None if crossing is None else crossing[0]
    out["quotes_seen"] = len(quotes)
    if filled is None:
        rm = mt5.order_send({"action": mt5.TRADE_ACTION_REMOVE, "order": ticket})
        out["status"] = "not_filled"
        out["remove_retcode"] = getattr(rm, "retcode", None)
        late = deals_of(mt5, ticket, since)  # filled between the last check and the removal
        if not late:
            out["quotes"] = quotes[-200:]
            return out
        filled = late[0]
        out["status"] = "filled_during_cancel"
    else:
        out["status"] = "filled"
    out.update(
        fill_ms=int(filled.time_msc),
        fill_price=float(filled.price),
        fill_volume=float(filled.volume),
        commission=float(filled.commission),
        fee=float(getattr(filled, "fee", 0.0)),
        price_improvement_points=round(
            ((price - filled.price) if side == "buy" else (filled.price - price)) / point, 1
        ),
    )
    # markouts from the moment the fill was seen: mid minus fill price, signed for the side
    marks: dict[str, float | None] = {}
    t0 = time.monotonic()
    sign = 1 if side == "buy" else -1
    for horizon in MARKOUTS_S:
        while time.monotonic() - t0 < horizon:
            time.sleep(POLL_S)
        t = mt5.symbol_info_tick(symbol)
        mid = (t.bid + t.ask) / 2 if t is not None else None
        marks[f"markout_{horizon}s_usd_per_oz"] = (
            None if mid is None else round(sign * (mid - filled.price), 4)
        )
    out.update(marks)
    for p in mt5.positions_get(symbol=symbol) or ():
        if p.magic == MAGIC:
            out["close"] = close(mt5, symbol, info, p)
    out["quotes"] = quotes[-200:]
    return out


def connect(terminal: str, *, attach: bool) -> tuple[Any, int]:
    """(MetaTrader5 module, 0) once a terminal is logged in, else (None, exit code)."""
    import MetaTrader5 as mt5  # type: ignore[import-not-found]  # Windows-only package

    if attach:
        if not mt5.initialize(path=terminal, timeout=60000) or mt5.account_info() is None:
            print("no logged-in terminal to attach to:", mt5.last_error())
            return None, 3
        return mt5, 0
    login_raw = "".join(c for c in os.environ.get("MT5_DEMO_LOGIN", "") if c.isdigit())
    password, server = os.environ.get("MT5_DEMO_PASSWORD", ""), os.environ.get("MT5_DEMO_SERVER", "")
    missing = [n for n, v in (("MT5_DEMO_LOGIN", login_raw), ("MT5_DEMO_PASSWORD", password), ("MT5_DEMO_SERVER", server)) if not v]  # fmt: skip
    if missing:
        print("missing secrets:", ", ".join(missing))
        return None, 2
    if not start_terminal(mt5, terminal, int(login_raw), password, server):
        print("login refused:", mt5.last_error())
        return None, 3
    return mt5, 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--terminal", required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--symbol", default="XAUUSD")
    ap.add_argument("--rounds", type=int, default=20)
    ap.add_argument("--wait", type=float, default=60.0)
    ap.add_argument(
        "--attach", action="store_true", help="use the account already logged in to the running terminal"
    )
    a = ap.parse_args()
    if not 1 <= a.rounds <= MAX_ROUNDS:
        print(f"--rounds must be 1..{MAX_ROUNDS}")
        return 2
    mt5, code = connect(a.terminal, attach=a.attach)
    if mt5 is None:
        return code
    a.out.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {"tool": "scripts/mt5_demo_limit_probe.py", "symbol": a.symbol, "rounds": []}
    info = None
    try:
        acc = mt5.account_info()
        if int(acc.trade_mode) != int(mt5.ACCOUNT_TRADE_MODE_DEMO):
            print("refused: not a DEMO account; nothing was sent")
            return 4
        report["company"] = acc.company
        if not mt5.symbol_select(a.symbol, True):
            print("symbol not available:", mt5.last_error())
            names = [str(x.name) for x in mt5.symbols_get() or ()]
            report["similar_symbols"] = [n for n in names if any(k in n.upper() for k in ("XAU", "BTC", "ETH"))]  # fmt: skip
            print("similar symbols on this server:", report["similar_symbols"])
            return 5
        info = mt5.symbol_info(a.symbol)
        report |= {
            "digits": info.digits,
            "point": info.point,
            "volume": info.volume_min,
            "contract_size": info.trade_contract_size,
            "started_at": datetime.now(UTC).isoformat(timespec="seconds"),
        }
        if not market_moving(mt5, a.symbol):
            report["status"] = "market_closed: no new quote within 60 s, nothing was sent"
            return 6
        for i in range(a.rounds):
            side = "buy" if i % 2 == 0 else "sell"
            try:
                report["rounds"].append(one_round(mt5, a.symbol, info, side, a.wait))
            finally:
                report.setdefault("cleanup", []).extend(cleanup(mt5, a.symbol, info))
            print(i, side, report["rounds"][-1]["status"], flush=True)
        report["status"] = "done"
        return 0
    finally:
        if info is not None:
            report.setdefault("cleanup", []).extend(cleanup(mt5, a.symbol, info))
        report["finished_at"] = datetime.now(UTC).isoformat(timespec="seconds")
        (a.out / "mt5_limit_probe.json").write_text(json.dumps(report, indent=1, default=str) + "\n")
        mt5.shutdown()


if __name__ == "__main__":
    sys.exit(main())
