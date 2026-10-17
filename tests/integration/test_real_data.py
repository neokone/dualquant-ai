"""Committed real MEXC snapshots: integrity, quality, and an engine run with observed funding."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

import pandas as pd

from dualquant.common.events import EngineId
from dualquant.config.models import DualQuantConfig
from dualquant.data.mexc import funding_series
from dualquant.data.quality import Severity, check_bars
from dualquant.data.snapshots import latest_snapshot, read_snapshot
from dualquant.engines.runner import run_engine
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
