"""Tokyo recordings -> best bid and offer with sizes on the receipt clock (MEXC, Binance, OKX)."""

from __future__ import annotations

import json
import math
from pathlib import Path

from dualquant.data import top_of_book as tob
from dualquant.data.mexc_spot import HEADER
from tests.unit.test_mexc_spot import T0, _depth


def _text_frames(path: Path, frames: list[tuple[int, dict[str, object] | bytes]]) -> Path:
    with path.open("wb") as out:
        for t, msg in frames:
            p = msg if isinstance(msg, bytes) else json.dumps(msg).encode()
            out.write(HEADER.pack(t, len(p), 1) + p)
    return path


def test_mexc_best_levels_and_unsynced_mark(tmp_path: Path) -> None:
    ms = 1_000_000
    frames = [
        (T0 + 1 * ms, _depth("XRPUSDT", 1, 1, 3, [("2.0000", "5")], [])),  # no snapshot bridges it
        (T0 + 2 * ms, _depth("XRPUSDT", 2, 10, 11, [("2.0001", "7")], [("2.0004", "3")])),
        (T0 + 3 * ms, _depth("BTCUSDT", 3, 10, 11, [("1", "1")], [("2", "1")])),  # other symbol
        (T0 + 4 * ms, _depth("XRPUSDT", 4, 12, 12, [], [("2.0004", "0")])),  # best ask removed
        (T0 + 5 * ms, _depth("XRPUSDT", 5, 14, 14, [("2.0002", "1")], [])),  # gap: book dropped
    ]
    f = tmp_path / "frames.bin"
    with f.open("wb") as out:
        for t, p in frames:
            out.write(HEADER.pack(t, len(p), 0) + p)
    s = tmp_path / "snapshots.jsonl"
    snap = {"lastUpdateId": 10, "bids": [["2.0000", "4"]], "asks": [["2.0004", "1"], ["2.0006", "2"]]}
    s.write_text(json.dumps({"symbol": "XRPUSDT", "recv_ns": T0, "body": snap}) + "\n")
    a = tob.mexc_quotes(f, s, "XRPUSDT").arrays()
    assert a["t"].tolist() == [T0 + 1 * ms, T0 + 2 * ms, T0 + 4 * ms, T0 + 5 * ms]
    assert math.isnan(a["bid"][0]) and math.isnan(a["ask"][3])
    assert (a["bid"][1], a["bid_qty"][1], a["ask"][1], a["ask_qty"][1]) == (2.0001, 7.0, 2.0004, 3.0)
    assert (a["ask"][2], a["ask_qty"][2]) == (2.0006, 2.0)


def test_binance_book_ticker(tmp_path: Path) -> None:
    def bt(u: int, b: str, a: str) -> dict[str, object]:
        return {
            "stream": "xrpusdt@bookTicker",
            "data": {"u": u, "s": "XRPUSDT", "b": b, "B": "10", "a": a, "A": "20"},
        }

    f = _text_frames(
        tmp_path / "frames.bin",
        [
            (1, bt(5, "2.5", "2.5001")),
            (2, {"stream": "xrpusdt@trade", "data": {"p": "2.5"}}),
            (3, {"stream": "btcusdt@bookTicker", "data": {"u": 1, "b": "1", "B": "1", "a": "2", "A": "1"}}),
            (4, bt(4, "2.6", "2.5")),  # backwards and crossed
            (5, bt(6, "2.5001", "2.5002")),
        ],
    )
    q = tob.binance_quotes(f, "XRPUSDT")
    assert (q.t, q.dropped, q.backwards) == ([1, 5], 1, 1)
    assert (q.bid_qty[0], q.ask_qty[0]) == (10.0, 20.0)


def test_okx_bbo_with_sizes(tmp_path: Path) -> None:
    def push(seq: int, bid: list[str], ask: list[str]) -> dict[str, object]:
        row = {"bids": [bid] if bid else [], "asks": [ask], "ts": "1", "seqId": seq}
        return {"arg": {"channel": "bbo-tbt", "instId": "XRP-USDT"}, "data": [row]}

    f = _text_frames(
        tmp_path / "frames.bin",
        [
            (1, b"pong"),
            (2, push(3, ["2.5", "100", "0", "2"], ["2.5002", "50", "0", "1"])),
            (3, push(4, [], ["2.5002", "50", "0", "1"])),
            (4, push(2, ["2.5001", "1", "0", "1"], ["2.5003", "2", "0", "1"])),
        ],
    )
    q = tob.okx_quotes(f, "XRP-USDT")
    assert (q.t, q.dropped, q.backwards) == ([2, 4], 1, 1)
    assert (q.bid_qty[0], q.ask_qty[0], q.ask[1]) == (100.0, 50.0, 2.5003)
