"""Hourly bars through the engine: a time-of-day signal enters and exits at the intended hours."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

import pandas as pd

from dualquant.common.deterministic import SeedRegistry
from dualquant.common.events import EngineId
from dualquant.config.loader import load_config
from dualquant.data.synthetic import random_walk_bars
from dualquant.engines.runner import EngineSession
from dualquant.strategies.catalog import RND_CATALOG, signal_strategy_factory
from tests.engines_helpers import ROOT, run_spec

ENGINE = EngineId.ENGINE_A_CRYPTO


def test_time_of_day_fills_at_the_window_edges_on_hourly_bars() -> None:
    cfg = load_config(ROOT / "config")
    bars = random_walk_bars(
        SeedRegistry(5),
        "rnd",
        start="2024-01-01",
        periods=24 * 6,
        freq="1h",
        start_price=60_000.0,
        vol_per_bar=0.002,
    )
    entry = RND_CATALOG["tod_21_23"]
    trade_start = pd.Timestamp("2024-01-03", tz="UTC")
    factory = signal_strategy_factory(
        entry.make_signal,
        ENGINE,
        cfg.risk_a,
        int(trade_start.value),
        stop_atr=entry.stop_atr,
        atr_period=entry.atr_period,
    )
    run = replace(
        run_spec(ENGINE, bars=bars),
        bar_freq=pd.Timedelta(hours=1),
        strategy_factory=factory,
        strategy_label="tod",
    )
    session = EngineSession(run)
    try:
        assert str(session.bar_type).endswith("-1-HOUR-MID-INTERNAL")
        session.feed(bars)
        fills = session.engine.trader.generate_order_fills_report()
        hours = pd.to_datetime(fills["ts_last"], utc=True).dt.hour.tolist()
        sides = fills["side"].astype(str).tolist()
    finally:
        session.dispose()
    days = 3  # 2024-01-03, -04, -05 windows; the 2024-01-06 window is cut by the end of data
    assert len(hours) >= 2 * days
    entries = [h for h, s in zip(hours, sides, strict=True) if s.endswith("BUY")]
    exits = [h for h, s in zip(hours, sides, strict=True) if s.endswith("SELL")]
    # decisions at the 21:00 and 23:00 closes fill on the next bar's open, just after the hour
    assert set(entries) == {21} and set(exits) <= {21, 22, 23}
    assert exits.count(23) >= days - 1  # protective stops may close a window early
    assert Decimal(run.starting_capital) == Decimal("1000")
