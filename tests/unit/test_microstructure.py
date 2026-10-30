"""Microstructure research helpers and the Tardis free-day client (no network)."""

from __future__ import annotations

import gzip
from datetime import date
from pathlib import Path

import numpy as np
import pytest

from dualquant.common.errors import DataError
from dualquant.data.tardis import TardisFile, url_for, verify_manifest, write_manifest
from dualquant.research import microstructure as ms


def quotes(rows: list[tuple[int, float, float, float, float]]) -> ms.Quotes:
    t, bid, bq, ask, aq = (np.array(c) for c in zip(*rows, strict=True))
    return ms.Quotes(t.astype("int64"), bid, ask, bq, aq, 0)


def test_only_free_days_are_requested() -> None:
    url = url_for("mexc-futures", "quotes", date(2026, 9, 1), "BTC_USDT")
    assert url == "https://datasets.tardis.dev/v1/mexc-futures/quotes/2026/09/01/BTC_USDT.csv.gz"
    with pytest.raises(DataError, match="TARDIS_NOT_FREE"):
        url_for("mexc-futures", "quotes", date(2026, 9, 2), "BTC_USDT")
    with pytest.raises(DataError, match="TARDIS_DATA_TYPE"):
        url_for("mexc-futures", "orders", date(2026, 9, 1), "BTC_USDT")


def test_manifest_detects_a_changed_file(tmp_path: Path) -> None:
    f = tmp_path / "x/quotes/2026-09-01/S.csv.gz"
    f.parent.mkdir(parents=True)
    f.write_bytes(gzip.compress(b"a,b\n1,2\n"))
    import hashlib

    row = TardisFile(
        "x",
        "quotes",
        "2026-09-01",
        "S",
        "x/quotes/2026-09-01/S.csv.gz",
        f.stat().st_size,
        hashlib.sha256(f.read_bytes()).hexdigest(),
    )
    write_manifest([row], tmp_path / "m.json")
    assert verify_manifest(tmp_path / "m.json", tmp_path) == [row]
    f.write_bytes(gzip.compress(b"a,b\n1,3\n"))
    with pytest.raises(DataError, match="TARDIS_DIGEST_MISMATCH"):
        verify_manifest(tmp_path / "m.json", tmp_path)
    f.unlink()
    with pytest.raises(DataError, match="TARDIS_MISSING"):
        verify_manifest(tmp_path / "m.json", tmp_path)


def test_ofi_matches_cont_kukanov_stoikov_by_hand() -> None:
    q = quotes(
        [
            (1, 100.0, 5, 101.0, 5),
            (2, 100.0, 7, 101.0, 5),  # bid size +2: e = +2
            (3, 100.5, 3, 101.0, 5),  # bid improves: e = +3
            (4, 100.5, 3, 100.9, 4),  # ask improves: e = -4
            (5, 100.4, 6, 100.9, 4),  # bid drops: e = -3 (old queue gone)
        ]
    )
    assert ms.ofi_events(q).tolist() == [0.0, 2.0, 3.0, -4.0, -3.0]


def test_state_at_is_the_last_update_not_after() -> None:
    q = quotes([(10, 1, 1, 2, 1), (20, 1, 1, 2, 1)])
    assert ms.state_at(q, np.array([5, 10, 15, 20, 25])).tolist() == [-1, 0, 0, 1, 1]


def test_taker_fills_at_the_opposite_quote_after_latency_and_pays_fees() -> None:
    us = ms.US
    q = quotes(
        [
            (0, 100.0, 1, 100.1, 1),
            (us // 10, 100.5, 1, 100.6, 1),  # moves before our order arrives (100 ms)
            (2 * us, 101.0, 1, 101.1, 1),
            (3 * us, 99.0, 1, 99.1, 1),
        ]
    )
    r = ms.taker_backtest(
        q, np.array([0, us // 2]), np.array([1, 1]), horizon_s=2.0, latency_ms=100, fee_bps=4
    )
    # one trade only (the second signal arrives while busy): buy at 100.6 at 0.1 s, sell at 101.0 at 2.1 s
    assert r.trades == 1
    assert r.gross_bps == pytest.approx((101.0 / 100.6 - 1) * 1e4)
    assert r.net_bps == pytest.approx(r.gross_bps - 8)


def test_grid_normalises_with_past_depth_only() -> None:
    us = ms.US
    rows = [(i * us // 2, 100.0 + (i % 3) * 0.1, 1.0 + i, 101.0, 2.0) for i in range(60)]
    g = ms.grid(quotes(rows), 1, depth_window=5)
    later = quotes([*rows[:40], *[(t, b, bq * 100, a, aq * 100) for t, b, bq, a, aq in rows[40:]]])
    g2 = ms.grid(later, 1, depth_window=5)
    k = np.searchsorted(g.end, rows[40][0])  # intervals ending before the change are identical
    np.testing.assert_array_equal(g.ofi[:k], g2.ofi[:k])


def test_lead_lag_sign_convention() -> None:
    rng = np.random.default_rng(1)
    b = rng.normal(size=5000)
    a = np.roll(b, 2)  # a copies b two steps later: b leads
    ll = ms.lead_lag(a, b, 3)
    assert max(ll, key=lambda k: ll[k]) == 2


def test_micro_price_leans_toward_the_thin_side() -> None:
    q = ms.Quotes(
        np.array([1, 2]),
        np.array([100.0, 100.0]),
        np.array([101.0, 101.0]),
        np.array([150.0, 50.0]),
        np.array([50.0, 50.0]),
        0,
    )
    assert ms.micro_price(q)[0] == 100.75 and ms.micro_price(q)[1] == 100.5
    assert ms.book_imbalance_top(q)[0] == 0.5 and ms.book_imbalance_top(q)[1] == 0.0


def test_vpin_is_one_on_one_sided_flow_and_zero_on_balanced_flow() -> None:
    t = np.arange(8)
    _, one = ms.vpin(t, np.full(8, 5.0), np.ones(8, bool), bucket_volume=10.0, window=2)
    _, zero = ms.vpin(t, np.full(8, 5.0), np.array([1, 0] * 4, bool), bucket_volume=10.0, window=2)
    assert np.allclose(one, 1.0) and np.allclose(zero, 0.0) and len(one) == 3


def test_vpin_splits_a_trade_across_buckets() -> None:
    closes, v = ms.vpin(np.array([1, 2]), np.array([15.0, 5.0]), np.array([True, False]), 10.0, 1)
    assert list(closes) == [1, 2] and np.allclose(v, [1.0, 0.0])
