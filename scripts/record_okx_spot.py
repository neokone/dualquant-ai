"""Record OKX Spot best bid/offer and trades (lead venue for H-MM_LEADLAG_OKX).

OKX's public WebSocket (``wss://ws.okx.com/ws/v5/public``; port 8443 is refused from this host)
pushes the best bid and offer tick by tick (``bbo-tbt``, every change, at most every 10 ms) and
every trade (``trades``), JSON, each with the venue's ``ts`` in milliseconds and a ``seqId``.
Frames are stored raw with the local receipt time in the layout of
``scripts/record_mexc_spot.py`` (kind 1 = text), so both recordings share one clock. No key, no
order: public market data only.

Layout under ``data/external/okx_spot/<session>/`` (ignored by git):
  frames.bin   repeated [int64 recv_ns][uint32 length][uint8 kind][payload], big-endian
  events.jsonl connections, disconnections and errors
"""

from __future__ import annotations

import argparse
import json
import struct
import sys
import time
from pathlib import Path

from websockets.sync.client import connect

ROOT = Path(__file__).resolve().parents[1]
WS_URL = "wss://ws.okx.com/ws/v5/public"
HEADER = struct.Struct(">qIB")


class Recorder:
    def __init__(self, out: Path, symbols: list[str]) -> None:
        out.mkdir(parents=True, exist_ok=True)
        self.frames = (out / "frames.bin").open("ab")
        self.events = (out / "events.jsonl").open("a", encoding="utf-8")
        self.symbols = symbols

    def event(self, kind: str, **fields: object) -> None:
        self.events.write(json.dumps({"kind": kind, "ns": time.time_ns(), **fields}) + "\n")
        self.events.flush()

    def session(self, until_ns: int) -> None:
        args = [{"channel": c, "instId": s} for s in self.symbols for c in ("bbo-tbt", "trades")]
        with connect(WS_URL, open_timeout=15, close_timeout=5, max_size=2**22) as ws:
            ws.send(json.dumps({"op": "subscribe", "args": args}))
            self.event("connected", args=args)
            last_ping = time.monotonic()
            while time.time_ns() < until_ns:
                if time.monotonic() - last_ping > 20:  # OKX closes a connection silent for 30 s
                    ws.send("ping")
                    last_ping = time.monotonic()
                try:
                    msg = ws.recv(timeout=5)
                except TimeoutError:
                    continue
                recv = time.time_ns()
                kind, payload = (0, msg) if isinstance(msg, bytes) else (1, msg.encode())
                self.frames.write(HEADER.pack(recv, len(payload), kind) + payload)

    def run(self, hours: float) -> None:
        until = time.time_ns() + int(hours * 3600e9)
        backoff = 1.0
        while time.time_ns() < until:
            try:
                self.session(until)
                backoff = 1.0
            except Exception as exc:
                self.event("disconnected", error=repr(exc))
                time.sleep(backoff)
                backoff = min(backoff * 2, 60.0)
        self.frames.flush()
        self.event("stopped")


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--symbols", default="BTC-USDT,ETH-USDT")
    p.add_argument("--hours", type=float, default=6.0)
    p.add_argument("--session", default=time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()))
    a = p.parse_args()
    out = ROOT / "data/external/okx_spot" / a.session
    Recorder(out, a.symbols.split(",")).run(a.hours)
    print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
