"""MetaTrader 5 tick export -> UTC ticks, checked against the manifest."""

from __future__ import annotations

import gzip
import hashlib
import json
from pathlib import Path

import numpy as np
import pytest

from dualquant.data.xau_ticks import daily_break_hour_utc, read_mt5_dir

H = 3_600_000  # ms


def _export(tmp: Path, days: dict[str, list[tuple[int, float, float]]], offset: float) -> Path:
    files = {}
    for name, rows in days.items():
        text = "time_msc,bid,ask,flags\n" + "".join(f"{t},{b!r},{a!r},6\n" for t, b, a in rows)
        raw = gzip.compress(text.encode(), mtime=0)
        (tmp / name).write_bytes(raw)
        files[name] = {"ticks": len(rows), "sha256": hashlib.sha256(raw).hexdigest()}
    manifest = {
        "company": "Demo",
        "server": "Demo-1",
        "symbol": "XAUUSD",
        "server_offset_hours": offset,
        "files": files,
    }
    (tmp / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return tmp


def test_offset_cleaning_and_break(tmp_path: Path) -> None:
    day0 = 1_792_800_000_000 - 1_792_800_000_000 % (24 * H)  # a UTC midnight, in ms
    srv = day0 + 2 * H  # server clock two hours ahead of UTC
    rows = [
        (srv + 1 * H, 4000.10, 4000.30),
        (srv + 1 * H, 4000.20, 4000.40),  # same millisecond: dropped
        (srv + 2 * H, 4000.50, 4000.40),  # crossed: dropped
        (srv + 3 * H, 4001.00, 4001.20),
        (srv + 21 * H, 4002.00, 4002.20),  # long pause 03:00 -> 21:00 UTC
        (srv + 21 * H + 1000, 4002.10, 4002.30),
    ]
    ticks, manifest = read_mt5_dir(_export(tmp_path, {"XAUUSD_20261023.csv.gz": rows}, 2.0))
    assert manifest["symbol"] == "XAUUSD" and len(ticks) == 4
    assert ticks.t_ns[0] == (day0 + 1 * H) * 1_000_000  # back to UTC
    assert np.all(ticks.ask > ticks.bid) and np.all(ticks.bid_qty == 1.0)
    assert list(daily_break_hour_utc(ticks).values()) == [3.0]


def test_manifest_hash_is_checked(tmp_path: Path) -> None:
    d = _export(tmp_path, {"XAUUSD_20261023.csv.gz": [(1_000, 4000.0, 4000.2)]}, 0.0)
    (d / "XAUUSD_20261023.csv.gz").write_bytes(
        gzip.compress(b"time_msc,bid,ask,flags\n1000,4000.0,4000.3,6\n")
    )
    with pytest.raises(ValueError, match="SHA-256"):
        read_mt5_dir(d)
