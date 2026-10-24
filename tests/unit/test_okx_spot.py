"""OKX bbo-tbt recording -> lead-venue mid series."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from dualquant.data import okx_spot
from dualquant.data.mexc_spot import HEADER


def _push(inst: str, bid: str, ask: str, ts: int, seq: int) -> bytes:
    row = {
        "asks": [[ask, "1", "0", "1"]] if ask else [],
        "bids": [[bid, "1", "0", "1"]],
        "ts": str(ts),
        "seqId": seq,
    }
    return json.dumps({"arg": {"channel": "bbo-tbt", "instId": inst}, "data": [row]}).encode()


def test_read_bbo_and_both_clocks(tmp_path: Path) -> None:
    frames = [
        (1_000, b"pong"),
        (2_000, json.dumps({"event": "subscribe", "arg": {"channel": "bbo-tbt"}}).encode()),
        (3_000, _push("BTC-USDT", "100.0", "100.2", 5, 10)),
        (4_000, _push("BTC-USDT", "100.3", "100.2", 6, 11)),  # crossed: dropped
        (5_000, _push("BTC-USDT", "100.1", "", 7, 12)),  # empty side: dropped
        (6_000, _push("BTC-USDT", "100.4", "100.6", 4, 9)),  # sequence goes back, venue time too
        (7_000, json.dumps({"arg": {"channel": "trades", "instId": "BTC-USDT"}, "data": []}).encode()),
    ]
    f = tmp_path / "frames.bin"
    f.write_bytes(b"".join(HEADER.pack(t, len(p), 1) + p for t, p in frames))
    s = okx_spot.read_bbo(f)["BTC-USDT"]
    assert (s.dropped, s.seq_backwards, len(s.recv_ns)) == (2, 1, 2)
    t, m = okx_spot.lead_series(s)
    assert t.tolist() == [3_000, 6_000] and np.allclose(m, [100.1, 100.5])
    t, m = okx_spot.lead_series(s, venue_delay_ns=2_500_000)
    assert t.tolist() == [6_500_000, 7_500_000] and np.allclose(m, [100.5, 100.1])  # sorted by venue time
