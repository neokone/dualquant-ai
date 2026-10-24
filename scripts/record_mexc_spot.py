"""Record the MEXC Spot public order book and trades (research input for H-MM_SPOT_MEXC).

MEXC Spot pushes aggregated L2 diffs and trades every 10 ms over its public WebSocket, encoded
in protobuf (schemas: github.com/mexcdevelop/websocket-proto, Apache 2.0). Frames are stored raw
with the local receipt time, and a REST depth snapshot (5000 levels) is taken at every
(re)connection and every ``--snapshot-every`` seconds, so the book can be rebuilt offline and
every gap is visible. No key, no order: public market data only.

Layout under ``data/external/mexc_spot/<session>/`` (ignored by git):
  frames.bin      repeated [int64 recv_ns][uint32 length][uint8 kind][payload], big-endian;
                  kind 0 = binary protobuf push, 1 = text (subscription acks, pongs)
  snapshots.jsonl one REST snapshot per line: {"symbol", "recv_ns", "body"}
  events.jsonl    connections, disconnections and errors
"""

from __future__ import annotations

import argparse
import json
import struct
import sys
import threading
import time
import urllib.request
from pathlib import Path

from websockets.sync.client import connect

ROOT = Path(__file__).resolve().parents[1]
WS_URL = "wss://wbs-api.mexc.com/ws"
REST = "https://api.mexc.com/api/v3/depth?symbol={symbol}&limit=5000"
HEADER = struct.Struct(">qIB")


def snapshot(symbol: str) -> dict[str, object]:
    req = urllib.request.Request(REST.format(symbol=symbol), headers={"User-Agent": "dualquant-research/1.0"})  # noqa: S310
    with urllib.request.urlopen(req, timeout=20) as resp:  # noqa: S310 (fixed https base)
        body = json.loads(resp.read())
    return {"symbol": symbol, "recv_ns": time.time_ns(), "body": body}


class Recorder:
    def __init__(self, out: Path, symbols: list[str], snapshot_every: float) -> None:
        out.mkdir(parents=True, exist_ok=True)
        self.frames = (out / "frames.bin").open("ab")
        self.snaps = (out / "snapshots.jsonl").open("a", encoding="utf-8")
        self.events = (out / "events.jsonl").open("a", encoding="utf-8")
        self.symbols, self.snapshot_every = symbols, snapshot_every
        self.lock = threading.Lock()

    def event(self, kind: str, **fields: object) -> None:
        with self.lock:
            self.events.write(json.dumps({"kind": kind, "ns": time.time_ns(), **fields}) + "\n")
            self.events.flush()

    def take_snapshots(self) -> None:
        for s in self.symbols:
            try:
                row = snapshot(s)
            except (OSError, ValueError) as exc:
                self.event("snapshot_error", symbol=s, error=repr(exc))
                continue
            with self.lock:
                self.snaps.write(json.dumps(row) + "\n")
                self.snaps.flush()

    def early_snapshots(self) -> None:
        for delay in (2, 3, 10, 15):  # 2, 5, 15 and 30 s after connecting
            time.sleep(delay)
            self.take_snapshots()

    def session(self, until_ns: int) -> None:
        params = [f"spot@public.aggre.depth.v3.api.pb@10ms@{s}" for s in self.symbols]
        params += [f"spot@public.aggre.deals.v3.api.pb@10ms@{s}" for s in self.symbols]
        with connect(WS_URL, open_timeout=15, close_timeout=5, max_size=2**22) as ws:
            ws.send(json.dumps({"method": "SUBSCRIPTION", "params": params}))
            self.event("connected", params=params)
            # snapshot after subscribing: diffs buffered from here bridge the snapshot version.
            # The REST snapshot can lag the stream (on 2026-10-23 at 17:37 UTC it was 188
            # versions older than the first push, so nothing bridged it until the next periodic
            # one): a few more follow in the first 30 s so one of them bridges the stream.
            self.take_snapshots()
            threading.Thread(target=self.early_snapshots, daemon=True).start()
            last_ping = last_snap = time.monotonic()
            while time.time_ns() < until_ns:
                now = time.monotonic()
                if now - last_ping > 15:
                    ws.send(json.dumps({"method": "PING"}))
                    last_ping = now
                if now - last_snap > self.snapshot_every:
                    threading.Thread(target=self.take_snapshots, daemon=True).start()
                    last_snap = now
                try:
                    msg = ws.recv(timeout=5)
                except TimeoutError:
                    continue
                recv = time.time_ns()
                kind, payload = (0, msg) if isinstance(msg, bytes) else (1, msg.encode())
                with self.lock:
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
    p.add_argument("--symbols", default="BTCUSDT,ETHUSDT")
    p.add_argument("--hours", type=float, default=6.0)
    p.add_argument("--snapshot-every", type=float, default=600.0)
    p.add_argument("--session", default=time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()))
    a = p.parse_args()
    out = ROOT / "data/external/mexc_spot" / a.session
    Recorder(out, a.symbols.split(","), a.snapshot_every).run(a.hours)
    print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
