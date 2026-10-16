from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from dualquant.common.deterministic import SeedRegistry
from dualquant.common.errors import StorageError
from dualquant.data.quality import Severity, check_bars
from dualquant.data.synthetic import random_walk_bars
from dualquant.database.store import ArcticMarketDataStore, DatasetMetadata, content_hash

MIN = pd.Timedelta(minutes=1)
META = DatasetMetadata("ENGINE_A_CRYPTO", "BTCUSDT-PERP", "SYNTHETIC", "random_walk_bars", "1min", True)


def bars(n: int = 100, seed: int = 7, start: str = "2024-01-01") -> pd.DataFrame:
    return random_walk_bars(
        SeedRegistry(seed),
        "test",
        start=start,
        periods=n,
        freq="1min",
        start_price=60_000.0,
        vol_per_bar=0.001,
    )


@pytest.fixture
def store(tmp_path: Path) -> ArcticMarketDataStore:
    return ArcticMarketDataStore(tmp_path / "store", "test", MIN)


def test_synthetic_generator_is_deterministic_and_flagged() -> None:
    a, b = bars(), bars()
    pd.testing.assert_frame_equal(a, b)
    assert a.attrs["synthetic"] is True
    assert not bars(seed=8).equals(a)
    assert check_bars(a, MIN).passed and not check_bars(a, MIN).findings


@pytest.mark.parametrize(
    ("mutate", "code"),
    [
        (lambda f: f.iloc[[0, 0, *range(1, len(f))]], "DUPLICATE_TIMESTAMP"),
        (lambda f: f.iloc[::-1], "NON_MONOTONIC_TIME"),
        (lambda f: f.assign(close=np.where(np.arange(len(f)) == 3, np.nan, f["close"])), "NON_FINITE_VALUE"),
        (lambda f: f.assign(high=f["low"] - 1), "IMPOSSIBLE_OHLCV"),
        (lambda f: f.assign(volume=-1.0), "IMPOSSIBLE_OHLCV"),
        (lambda f: f.drop(columns="volume"), "MISSING_COLUMNS"),
        (lambda f: f.tz_localize(None), "INDEX_NOT_UTC"),
    ],
)
def test_critical_quality_findings(mutate, code: str) -> None:  # type: ignore[no-untyped-def]
    report = check_bars(mutate(bars()), MIN)
    assert not report.passed and code in report.codes()


def test_gap_is_flagged_not_filled() -> None:
    frame = bars().drop(bars().index[10:15])
    report = check_bars(frame, MIN)
    assert report.passed
    gap = next(f for f in report.findings if f.check == "COVERAGE_GAP")
    assert gap.severity is Severity.WARNING and gap.count == 1
    assert len(frame) == 95  # nothing inserted


def test_write_read_roundtrip_and_metadata(store: ArcticMarketDataStore) -> None:
    frame = bars()
    receipt = store.write_batch("SYNTH_BTC_1M", frame, META)
    assert receipt.rows_written == 100 and not receipt.idempotent_noop
    part = store.read_range("SYNTH_BTC_1M", frame.index[10], frame.index[19])
    assert len(part) == 10 and part.attrs["synthetic"] is True
    pd.testing.assert_frame_equal(part, frame.iloc[10:20], check_freq=False)
    meta = store.get_metadata("SYNTH_BTC_1M")
    assert meta["content_hash"] == content_hash(frame) and meta["dataset"]["synthetic"] is True
    assert store.verify_integrity("SYNTH_BTC_1M").ok
    assert store.list_datasets() == ["SYNTH_BTC_1M"] and store.health_check()


def test_write_is_idempotent(store: ArcticMarketDataStore) -> None:
    first = store.write_batch("SYNTH_BTC_1M", bars(), META)
    again = store.write_batch("SYNTH_BTC_1M", bars(), META)
    assert again.idempotent_noop and again.version == first.version


def test_new_content_creates_new_version_old_one_readable(store: ArcticMarketDataStore) -> None:
    v0 = store.write_batch("SYNTH_BTC_1M", bars(seed=1), META)
    v1 = store.write_batch("SYNTH_BTC_1M", bars(seed=2), META)
    assert v1.version > v0.version
    old = store.read_range(
        "SYNTH_BTC_1M",
        pd.Timestamp("2024-01-01", tz="UTC"),
        pd.Timestamp("2024-01-02", tz="UTC"),
        version=v0.version,
    )
    assert content_hash(old) == v0.content_hash


def test_append_only_after_last_timestamp(store: ArcticMarketDataStore) -> None:
    full = bars(200)
    store.write_batch("SYNTH_BTC_1M", full.iloc[:100], META)
    receipt = store.append_batch("SYNTH_BTC_1M", full.iloc[100:])
    assert receipt.rows_written == 100 and store.verify_integrity("SYNTH_BTC_1M").ok
    with pytest.raises(StorageError) as err:
        store.append_batch("SYNTH_BTC_1M", full.iloc[150:])
    assert err.value.code == "APPEND_OVERLAP"


def test_bad_writes_refused(store: ArcticMarketDataStore) -> None:
    with pytest.raises(StorageError, match="QUALITY_REJECTED"):
        store.write_batch("SYNTH_BTC_1M", bars().assign(high=0.0), META)
    with pytest.raises(StorageError, match="INVALID_DATASET_ID"):
        store.write_batch("bad id", bars(), META)
    real_meta = DatasetMetadata("ENGINE_A_CRYPTO", "BTCUSDT-PERP", "X", "v1", "1min", False)
    with pytest.raises(StorageError, match="SYNTHETIC_MISLABELED"):
        store.write_batch("SYNTH_BTC_1M", bars(), real_meta)
    store.write_batch("SYNTH_BTC_1M", bars(), META)
    with pytest.raises(StorageError, match="NAIVE_TIMESTAMP"):
        store.read_range("SYNTH_BTC_1M", pd.Timestamp("2024-01-01"), pd.Timestamp("2024-01-02"))
    with pytest.raises(StorageError, match="DATASET_NOT_FOUND"):
        store.verify_integrity("UNKNOWN_SET")


def test_snapshots_are_immutable(store: ArcticMarketDataStore) -> None:
    store.write_batch("SYNTH_BTC_1M", bars(), META)
    store.snapshot("EXP_0001")
    with pytest.raises(StorageError, match="SNAPSHOT_EXISTS"):
        store.snapshot("EXP_0001")


def test_store_survives_reopen(tmp_path: Path) -> None:
    ArcticMarketDataStore(tmp_path / "s", "lib", MIN).write_batch("SYNTH_BTC_1M", bars(), META)
    reopened = ArcticMarketDataStore(tmp_path / "s", "lib", MIN)
    assert reopened.verify_integrity("SYNTH_BTC_1M").ok
