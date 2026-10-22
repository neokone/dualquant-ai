"""Committed real MEXC snapshots: integrity, quality, and an engine run with observed funding."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

import pandas as pd
import pytest

from dualquant.common.events import EngineId
from dualquant.config.models import DualQuantConfig
from dualquant.data.mexc import funding_series
from dualquant.data.quality import Severity, check_bars
from dualquant.data.snapshots import latest_snapshot, read_snapshot
from dualquant.engines.runner import run_engine
from dualquant.instruments.specs import load_spec
from dualquant.research.datasets import REAL_DATASETS, load_real_dataset
from dualquant.strategies.catalog import strategy_factory
from tests.conftest import ROOT
from tests.engines_helpers import run_spec

RAW = ROOT / "data/raw/mexc"


def test_committed_snapshots_verify_and_pass_quality() -> None:
    for prefix, freq in (("BTC_USDT_Min1_", "1min"), ("BTC_USDT_Min5_", "5min")):
        frame = read_snapshot(latest_snapshot(RAW, prefix))  # verifies sha256 and content hash
        assert not frame.attrs["synthetic"] and len(frame) > 40_000
        report = check_bars(frame, pd.Timedelta(freq))
        assert not [f for f in report.findings if f.severity is Severity.CRITICAL]
    funding = read_snapshot(latest_snapshot(RAW, "BTC_USDT_funding_"))
    assert (funding.cycle_hours == 8).all() and funding.funding_rate.abs().max() < 0.01


def test_engine_a_on_real_bars_with_observed_funding(config: DualQuantConfig) -> None:
    bars = read_snapshot(latest_snapshot(RAW, "BTC_USDT_Min1_")).iloc[:2880]
    funding = read_snapshot(latest_snapshot(RAW, "BTC_USDT_funding_"))
    series = funding_series(funding, bars.index[0], bars.index[-1] + pd.Timedelta(minutes=1))
    base = run_spec(EngineId.ENGINE_A_CRYPTO, capital="20", bars=bars)
    run = replace(
        base,
        funding=series,
        strategy_factory=strategy_factory("buy_and_hold", EngineId.ENGINE_A_CRYPTO, config.risk_a),
        strategy_label="buy_and_hold",
    )
    r = run_engine(run)
    assert not r.synthetic and "FUNDING: observed series" in r.validation_flags
    assert any(f.startswith("SPEC_APPLIED_RETROACTIVELY") for f in r.validation_flags)
    assert not any(
        f.startswith(("SPEC_ASSUMPTION:taker_fee", "SPEC_ASSUMPTION:tick_size")) for f in r.validation_flags
    )
    assert abs(Decimal(r.ledger_gap)) < Decimal("1e-6") and r.orders >= 1
    assert Decimal(r.carry) != 0  # two days hold across 6 settlements


@pytest.mark.parametrize("name", REAL_DATASETS)
def test_named_real_datasets_load_with_complete_funding(name: str) -> None:
    ds = load_real_dataset(name, ROOT)
    assert ds.engine_id is EngineId.ENGINE_A_CRYPTO and ds.bars.attrs["synthetic"] is False
    assert ds.bars.index.is_monotonic_increasing and ds.bars.index.is_unique
    assert (ds.bars.index.to_series().diff().dropna() >= ds.freq).all()
    assert ds.snapshot in ds.description
    if not ds.funding:  # hourly history predates published funding: windows are checked instead
        observed = ds.observed_funding
        assert observed is not None and observed.index[0] > ds.bars.index[0]
        assert ds.funding_between(ds.bars.index[0], ds.bars.index[0] + pd.Timedelta(days=30)) is None
        start = observed.index[0].ceil("D")
        window = ds.funding_between(start, start + pd.Timedelta(days=30))
        assert window is not None and len(window) == 91  # 30 days of 8 h cycles, both ends included
        return
    stamps = [t for t, _ in ds.funding]
    assert stamps == sorted(stamps) and len(stamps) >= (ds.bars.index[-1] - ds.bars.index[0]) // pd.Timedelta(
        "8h"
    )
    assert ds.bars.index[0].value <= stamps[0] and stamps[-1] <= (ds.bars.index[-1] + ds.freq).value


def test_unknown_dataset_is_refused() -> None:
    with pytest.raises(ValueError, match="unknown dataset"):
        load_real_dataset("binance_btc", ROOT)


@pytest.mark.parametrize("name", REAL_DATASETS)
def test_each_dataset_has_a_matching_spec_with_floored_fees(name: str) -> None:
    ds = load_real_dataset(name, ROOT)
    spec = load_spec(ROOT / "config/instruments" / ds.spec_file)
    assert ds.snapshot.startswith(f"{spec.symbol}_") and spec.venue == "MEXC"
    # history is never made cheaper than the public base fees, even when a contract shows 0 %
    assert spec.taker_fee >= Decimal("0.0004") and spec.maker_fee >= Decimal("0.0001")
    cycles = ds.observed_funding["cycle_hours"].unique() if ds.observed_funding is not None else []
    assert list(cycles) == [spec.carry_interval_hours]
