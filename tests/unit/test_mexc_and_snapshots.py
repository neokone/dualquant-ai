from __future__ import annotations

import json
import urllib.error
from decimal import Decimal
from pathlib import Path

import pandas as pd
import pytest

from dualquant.common.errors import DataError
from dualquant.data.mexc import BASE_URL, MexcPublicClient, _urllib_fetch, funding_series
from dualquant.data.snapshots import latest_snapshot, read_snapshot, write_snapshot
from dualquant.simulation.carry import CarrySchedule

START = 1_790_000_040  # aligned to 60 s


def kline_payload(times: list[int], price: float = 100.0) -> dict[str, object]:
    n = len(times)
    p = [price + i for i in range(n)]
    return {
        "time": times,
        "open": p,
        "close": p,
        "high": [x + 1 for x in p],
        "low": [x - 1 for x in p],
        "vol": [10.0] * n,
        "amount": [1000.0] * n,
        "realOpen": p,
        "realClose": p,
        "realHigh": [x + 1 for x in p],
        "realLow": [x - 1 for x in p],
    }


class FakeVenue:
    def __init__(self, responses: list[object]) -> None:
        self.responses, self.urls = list(responses), []

    def __call__(self, url: str, timeout: float) -> bytes:
        self.urls.append(url)
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return json.dumps(r).encode() if not isinstance(r, bytes) else r


def ok(data: object) -> dict[str, object]:
    return {"success": True, "code": 0, "data": data}


def client(venue: FakeVenue, sleeps: list[float] | None = None) -> MexcPublicClient:
    log = sleeps if sleeps is not None else []
    return MexcPublicClient(fetch=venue, sleep=log.append, min_interval_s=0.0)


def test_klines_paginate_validate_and_trim() -> None:
    first = [START + 60 * i for i in range(2000)]
    second = [START + 60 * (2000 + i) for i in range(10)]
    venue = FakeVenue([ok(kline_payload(first)), ok(kline_payload([*second, second[-1]]))])
    frame = client(venue).klines("BTC_USDT", "Min1", START, START + 60 * 2010)
    assert len(frame) == 2010 and frame.index.is_monotonic_increasing and not frame.attrs["synthetic"]
    assert list(frame.columns[:5]) == ["open", "high", "low", "close", "volume"]
    assert "end=" + str(START + 60 * 1999) in venue.urls[0]  # inclusive end bound handled
    with pytest.raises(ValueError):
        client(FakeVenue([])).klines("BTC_USDT", "Min1", START + 1, START + 120)


@pytest.mark.parametrize(
    ("payload", "code"),
    [
        ({"success": False, "code": 510, "msg": "x"}, "MEXC_API"),
        (ok({"time": [START]}), "MEXC_SCHEMA"),
        (ok({**kline_payload([START, START + 60]), "vol": [1.0]}), "MEXC_SCHEMA"),
        (ok({**kline_payload([START]), "realClose": [float("nan")]}), "MEXC_SCHEMA"),
        (b"<html>", "MEXC_SCHEMA"),
        (ok(kline_payload([START + 30])), "MEXC_SCHEMA"),
    ],
)
def test_malformed_payloads_fail_closed(payload: object, code: str) -> None:
    with pytest.raises(DataError, match=code):
        client(FakeVenue([payload])).klines("BTC_USDT", "Min1", START, START + 120)


def test_retries_with_backoff_then_gives_up() -> None:
    sleeps: list[float] = []
    venue = FakeVenue([urllib.error.URLError("down"), TimeoutError(), ok({"symbol": "BTC_USDT"})])
    assert client(venue, sleeps).contract_detail("BTC_USDT")["symbol"] == "BTC_USDT"
    assert sleeps == [2.0, 4.0]
    http500 = urllib.error.HTTPError("u", 503, "busy", {}, None)  # type: ignore[arg-type]
    with pytest.raises(DataError, match="MEXC_UNREACHABLE"):
        client(FakeVenue([http500] * 5)).contract_detail("BTC_USDT")
    http404 = urllib.error.HTTPError("u", 404, "nf", {}, None)  # type: ignore[arg-type]
    venue404 = FakeVenue([http404, ok({})])
    with pytest.raises(DataError, match="MEXC_HTTP"):
        client(venue404).contract_detail("BTC_USDT")
    assert len(venue404.urls) == 1  # client errors are not retried
    with pytest.raises(DataError, match="MEXC_URL"):
        _urllib_fetch("file:///etc/passwd", 1.0)
    assert BASE_URL.startswith("https://")


def test_throttle_spaces_requests() -> None:
    sleeps: list[float] = []
    now = iter([0.0, 0.1, 0.1])
    c = MexcPublicClient(
        fetch=FakeVenue([ok({"symbol": "X"})] * 2),
        sleep=sleeps.append,
        clock=lambda: next(now),
        min_interval_s=0.25,
    )
    c.contract_detail("X")
    c.contract_detail("X")
    assert sleeps == [pytest.approx(0.15)]


def test_funding_history_and_series() -> None:
    settle = [1_792_166_400_000 - 28_800_000 * i for i in range(3)]
    rows = [
        {"symbol": "BTC_USDT", "fundingRate": 0.0001 * (i + 1), "settleTime": t, "collectCycle": 8}
        for i, t in enumerate(settle)
    ]
    pages = [ok({"resultList": rows[:2], "totalPage": 2}), ok({"resultList": rows[2:], "totalPage": 2})]
    frame = client(FakeVenue(pages)).funding_history("BTC_USDT", page_size=2)
    assert len(frame) == 3 and frame.index.is_monotonic_increasing
    series = funding_series(frame, frame.index[0], frame.index[-1])
    assert series[-1] == (int(frame.index[-1].value), Decimal("0.0001"))
    with pytest.raises(DataError, match="FUNDING_GAP"):
        funding_series(frame.drop(frame.index[1]), frame.index[0], frame.index[-1])
    bad = [{**rows[0], "fundingRate": 0.5}]
    with pytest.raises(DataError, match="implausible"):
        client(FakeVenue([ok({"resultList": bad, "totalPage": 1})])).funding_history("BTC_USDT")


def test_observed_funding_signs_and_missing_boundary() -> None:
    s = CarrySchedule(
        "X", 8, 0, Decimal("0.1"), Decimal("0.1"), Decimal(1), "USDT", rate_series=((0, Decimal("0.0002")),)
    )
    assert s.rate_for(0, long=True) == Decimal("0.0002") and s.rate_for(0, long=False) == Decimal("-0.0002")
    with pytest.raises(DataError, match="FUNDING_MISSING"):
        s.rate_for(28_800_000_000_000, long=True)


def test_snapshot_round_trip_immutability_and_tamper(tmp_path: Path) -> None:
    frame = client(FakeVenue([ok(kline_payload([START, START + 60, START + 120]))])).klines(
        "BTC_USDT", "Min1", START, START + 180
    )
    m = write_snapshot(frame, tmp_path, "s1", {"retrieved_at": "2026-10-16T00:00:00+00:00"})
    back = read_snapshot(m)
    pd.testing.assert_frame_equal(back, frame, check_freq=False)
    assert back.attrs["synthetic"] is False and back.attrs["snapshot"] == "s1"
    assert (
        write_snapshot(frame, tmp_path, "s1", {"retrieved_at": "2026-10-16T00:00:00+00:00"}) == m
    )  # idempotent
    other = frame.copy()
    other.iloc[0, 0] += 1
    with pytest.raises(DataError, match="SNAPSHOT_IMMUTABLE"):
        write_snapshot(other, tmp_path, "s1", {})
    assert latest_snapshot(tmp_path, "s") == m
    data = tmp_path / "s1.csv.gz"
    data.write_bytes(data.read_bytes()[:-3] + b"xyz")
    with pytest.raises(DataError, match="SNAPSHOT_TAMPERED"):
        read_snapshot(m)
    synthetic = frame.copy()
    synthetic.attrs["synthetic"] = True
    with pytest.raises(DataError, match="SNAPSHOT_SYNTHETIC"):
        write_snapshot(synthetic, tmp_path, "s2", {})
    with pytest.raises(DataError, match="SNAPSHOT_NOT_FOUND"):
        latest_snapshot(tmp_path, "zzz")
