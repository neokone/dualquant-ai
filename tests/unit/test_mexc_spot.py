"""MEXC Spot recording -> Tardis-layout rows: protobuf decoding, rebuild by version, gaps,
snapshot checks, trade sides and the two feed clocks."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from dualquant.data import mexc_spot as m

T0 = 1_792_729_000_000_000_000


def _varint(v: int) -> bytes:
    out = bytearray()
    while True:
        b = v & 0x7F
        v >>= 7
        if v:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _len(number: int, body: bytes) -> bytes:
    return _varint(number << 3 | 2) + _varint(len(body)) + body


def _int(number: int, v: int) -> bytes:
    return _varint(number << 3) + _varint(v)


def _depth(
    sym: str, send_ms: int, v0: int, v1: int, bids: list[tuple[str, str]], asks: list[tuple[str, str]]
) -> bytes:
    def lv(p: str, q: str) -> bytes:
        return _len(1, p.encode()) + _len(2, q.encode())

    body = b"".join(_len(1, lv(p, q)) for p, q in asks) + b"".join(_len(2, lv(p, q)) for p, q in bids)
    body += _len(4, str(v0).encode()) + _len(5, str(v1).encode())
    return _len(1, b"spot@public.aggre.depth") + _len(3, sym.encode()) + _int(6, send_ms) + _len(313, body)


def _deal(sym: str, send_ms: int, price: str, qty: str, trade_type: int, time_ms: int) -> bytes:
    item = _len(1, price.encode()) + _len(2, qty.encode()) + _int(3, trade_type) + _int(4, time_ms)
    item += _len(5, b"id1")
    return (
        _len(1, b"spot@public.aggre.deals")
        + _len(3, sym.encode())
        + _int(6, send_ms)
        + _len(314, _len(1, item))
    )


def _write(
    tmp: Path, frames: list[tuple[int, bytes]], snaps: list[tuple[int, list[list[str]], list[list[str]]]]
) -> tuple[Path, Path]:
    f = tmp / "frames.bin"
    with f.open("wb") as out:
        out.write(m.HEADER.pack(T0, 2, 1) + b"{}")  # a text frame is skipped
        for recv, payload in frames:
            out.write(m.HEADER.pack(recv, len(payload), 0) + payload)
        out.write(m.HEADER.pack(T0, 99, 0) + b"cut")  # a record cut by the end of the file
    s = tmp / "snapshots.jsonl"
    s.write_text(
        "".join(
            json.dumps(
                {"symbol": "BTCUSDT", "recv_ns": T0, "body": {"lastUpdateId": v, "bids": b, "asks": a}}
            )
            + "\n"
            for v, b, a in snaps
        )
    )
    return f, s


def _rows(path: Path) -> list[list[str]]:
    return [line.split(",") for line in path.read_text().splitlines()[1:]]


def test_decoder_reads_depth_and_deals() -> None:
    d = m.decode_push(_depth("BTCUSDT", 5, 10, 12, [("100.00", "1.5")], [("100.01", "0")]))
    assert isinstance(d, m.DepthDiff)
    assert (d.symbol, d.send_ms, d.from_v, d.to_v) == ("BTCUSDT", 5, 10, 12)
    assert d.bids == [(100.0, 1.5, "100.00", "1.5")] and d.asks[0][1] == 0.0
    deals = m.decode_push(_deal("BTCUSDT", 7, "100.01", "0.2", 2, 6))
    assert isinstance(deals, list) and deals[0].side == -1 and deals[0].time_ms == 6
    with pytest.raises(ValueError, match="trade type"):
        m.decode_push(_deal("BTCUSDT", 7, "100.01", "0.2", 9, 6))
    with pytest.raises(ValueError, match="truncated"):
        list(m.fields(_len(1, b"abc")[:-1]))


def _book_frames() -> list[tuple[int, bytes]]:
    ms = 1_000_000
    return [
        (T0 + 1 * ms, _depth("BTCUSDT", 1, 5, 9, [("99.99", "9")], [])),  # before the snapshot: stale
        (T0 + 2 * ms, _depth("BTCUSDT", 2, 10, 11, [("100.00", "2")], [("100.02", "1")])),
        (
            T0 + 3 * ms,
            _deal("BTCUSDT", 3, "100.02", "0.1", 2, 3),
        ),  # at the ask: a buy, whatever tradeType says
        (T0 + 50 * ms, _depth("BTCUSDT", 50, 12, 12, [], [("100.02", "0")])),
        (T0 + 60 * ms, _deal("BTCUSDT", 60, "100.00", "0.1", 1, 60)),  # at the bid: a sell
        (T0 + 70 * ms, _depth("BTCUSDT", 70, 15, 15, [("100.01", "1")], [])),  # gap: 13, 14 missing
        (T0 + 80 * ms, _depth("BTCUSDT", 80, 16, 16, [("99.00", "1")], [])),
    ]


def test_rebuild_by_version_with_windows_gaps_and_checks(tmp_path: Path) -> None:
    snaps = [
        (10, [["100.00", "1"], ["99.98", "3"]], [["100.03", "4"]]),  # bridges the diff 10..11
        (12, [["100.00", "2"], ["99.98", "3"]], [["100.03", "4"]]),  # equals the book after diff 12
    ]
    frames, snap_file = _write(tmp_path, _book_frames(), snaps)
    windows = [m.Window("dev", T0, T0 + 40_000_000), m.Window("test", T0 + 40_000_000, T0 + 10**9)]
    stats = m.convert(frames, snap_file, ["BTCUSDT"], windows, out_dir=tmp_path / "out")["BTCUSDT"]
    assert (stats.stale, stats.unsynced_diffs, stats.resyncs, stats.gaps) == (0, 3, 1, 1)
    assert stats.verified == 1 and stats.mismatched == 0 and stats.crossed == 0
    dev = _rows(tmp_path / "out/BTCUSDT_dev_0_incremental_book_L2.csv")
    assert [r[4] for r in dev] == ["true"] * 4  # the first applied diff opens with the whole book
    assert [(r[5], r[6], r[7]) for r in dev] == [
        ("bid", "100.00", "2"),
        ("bid", "99.98", "3"),
        ("ask", "100.02", "1"),
        ("ask", "100.03", "4"),
    ]
    trades = _rows(tmp_path / "out/BTCUSDT_dev_0_trades.csv")
    assert [(r[5], r[2], r[3]) for r in trades] == [("buy", "3000", str((T0 + 3_000_000) // 1000))]
    test = _rows(tmp_path / "out/BTCUSDT_test_0_incremental_book_L2.csv")
    assert {r[4] for r in test} == {"true"} and ("ask", "100.02", "1") not in {
        (r[5], r[6], r[7]) for r in test
    }
    assert [r[5] for r in _rows(tmp_path / "out/BTCUSDT_test_0_trades.csv")] == ["sell"]
    assert stats.trade_type_agrees == 0  # both tradeType values disagreed with the book


def test_snapshot_mismatch_near_the_mid_is_reported(tmp_path: Path) -> None:
    snaps = [(10, [["100.00", "1"]], [["100.03", "4"]]), (12, [["100.00", "7"]], [["100.03", "4"]])]
    frames, snap_file = _write(tmp_path, _book_frames()[:4], snaps)
    w = [m.Window("dev", T0, T0 + 10**9)]
    stats = m.convert(frames, snap_file, ["BTCUSDT"], w, out_dir=tmp_path / "out")["BTCUSDT"]
    assert stats.mismatched == 1 and stats.mismatch_examples


def test_colocated_feed_uses_send_time(tmp_path: Path) -> None:
    snaps = [(10, [["100.00", "1"]], [["100.03", "4"]])]
    frames, snap_file = _write(tmp_path, _book_frames()[:3], snaps)
    w = [m.Window("dev", T0, T0 + 10**9)]
    m.convert(frames, snap_file, ["BTCUSDT"], w, out_dir=tmp_path / "out", feed_delay_us=2_500)
    depth = _rows(tmp_path / "out/BTCUSDT_dev_0_incremental_book_L2.csv")
    assert {(r[2], r[3]) for r in depth} == {("2000", "4500")}
    assert [(r[2], r[3]) for r in _rows(tmp_path / "out/BTCUSDT_dev_0_trades.csv")] == [("3000", "5500")]


def test_split_windows() -> None:
    w = m.split_windows(0, 20 * 10**9, warmup_s=10)
    assert (w[0].start_ns, w[0].end_ns, w[1].start_ns) == (10 * 10**9, 15 * 10**9, 15 * 10**9)
    with pytest.raises(ValueError, match="too short"):
        m.split_windows(0, 10**9)


def test_resync_inside_a_window_starts_a_new_segment(tmp_path: Path) -> None:
    snaps = [(10, [["100.00", "1"]], [["100.03", "4"]]), (14, [["100.00", "5"]], [["100.04", "2"]])]
    frames, snap_file = _write(tmp_path, _book_frames(), snaps)
    w = [m.Window("dev", T0, T0 + 10**9)]
    stats = m.convert(frames, snap_file, ["BTCUSDT"], w, out_dir=tmp_path / "out")["BTCUSDT"]
    assert (stats.gaps, stats.resyncs) == (1, 2)
    seg1 = _rows(tmp_path / "out/BTCUSDT_dev_1_incremental_book_L2.csv")
    # rebuilt from the snapshot at version 14 with diff 15 inside, then diff 16
    assert [r[4] for r in seg1] == ["true"] * 3 + ["false"]
    assert ("bid", "100.01", "1") in {(r[5], r[6], r[7]) for r in seg1[:3]}
    assert (seg1[-1][5], seg1[-1][6]) == ("bid", "99.00")
    seg1_diffs = _rows(tmp_path / "out/BTCUSDT_dev_0_incremental_book_L2.csv")
    assert all(int(r[3]) < (T0 + 70_000_000) // 1000 for r in seg1_diffs)
