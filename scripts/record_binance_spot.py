"""Record Binance Spot best bid/offer and trades (candidate lead venue, received in Tokyo).

Price-discovery studies put Binance first among centralized venues (Hasbrouck information share
close to 1 on ETH, arXiv:2506.08718). Binance refuses connections from US hosts, so this runs on
the Tokyo server only. The combined stream ``wss://stream.binance.com:9443/stream`` pushes every
best bid/offer change (``<sym>@bookTicker``, update id ``u``, no venue time: the receipt time in
Tokyo is the clock) and every trade (``<sym>@trade``, venue times ``E`` and ``T`` in ms). Frames are
stored raw with the local receipt time in the layout of ``scripts/record_mexc_spot.py`` (kind 1 =
text), so all recordings of the server share one clock. No key, no order: public data only.

Layout under ``data/external/binance_spot/<session>/`` (ignored by git):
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
WS_URL = "wss://stream.binance.com:9443/stream?streams="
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
        streams = "/".join(f"{s}@{c}" for s in self.symbols for c in ("bookTicker", "trade"))
        # Binance pings every 20 s and the client library answers; it closes every connection
        # after 24 h, which the reconnect loop of ``run`` absorbs
        with connect(WS_URL + streams, open_timeout=15, close_timeout=5, max_size=2**22) as ws:
            self.event("connected", streams=streams)
            while time.time_ns() < until_ns:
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
    p.add_argument("--symbols", default="btcusdt,ethusdt")
    p.add_argument("--hours", type=float, default=6.0)
    p.add_argument("--session", default=time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()))
    a = p.parse_args()
    out = ROOT / "data/external/binance_spot" / a.session
    Recorder(out, a.symbols.split(",")).run(a.hours)
    print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
