from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

import pandas as pd
import pytest

from dualquant.common.events import EngineId
from dualquant.config.models import DualQuantConfig
from dualquant.engines.runner import run_engine
from dualquant.strategies.catalog import CATALOG, strategy_factory
from tests.engines_helpers import run_spec

A, B = EngineId.ENGINE_A_CRYPTO, EngineId.ENGINE_B_GOLD


def run(config: DualQuantConfig, name: str, engine: EngineId = A, capital: str = "20", periods: int = 3000):  # type: ignore[no-untyped-def]
    limits = config.risk_a if engine is A else config.risk_b
    spec = replace(
        run_spec(engine, periods=periods, capital=capital),
        strategy_factory=strategy_factory(name, engine, limits),
        strategy_label=name,
    )
    return run_engine(spec)


def test_flat_baseline_never_trades(config: DualQuantConfig) -> None:
    r = run(config, "flat")
    assert r.orders == 0 and Decimal(r.net_pnl) == 0


@pytest.mark.parametrize("name", [n for n in CATALOG if n != "flat"])
def test_protected_limits_hold_in_simulation(config: DualQuantConfig, name: str) -> None:
    r = run(config, name)
    assert r.metrics is not None
    # drawdown may overshoot the limit only by execution after the bar that breached it
    assert r.metrics.max_drawdown <= float(config.risk_a.max_drawdown) + 0.02
    worst = min((float(t) for t in [r.metrics.avg_loss or 0.0]), default=0.0)
    assert worst >= -float(config.risk_a.max_risk_per_position) * 20 * 2  # stop + slippage, never unbounded
    assert not any(k.startswith("GATE_ERROR") for k in r.gate_refusals)
    assert r == run(config, name)  # deterministic


def test_gold_blocked_by_protected_notional_limit(config: DualQuantConfig) -> None:
    r = run(config, "buy_and_hold", engine=B, capital="2000")
    # sizing is capped to the protected notional: below the minimum gold lot, so no order at all
    assert r.orders == 0 and r.decisions.get("SIZE_BELOW_MINIMUM", 0) > 0
    assert "ENTRY" not in r.decisions


def test_warmup_window_never_trades(config: DualQuantConfig) -> None:
    from dualquant.strategies.catalog import signal_strategy_factory
    from dualquant.strategies.signals import BuyAndHold

    base = run_spec(A, periods=600, capital="20")
    start = base.bars.index[400] + pd.Timedelta(minutes=1)
    factory = signal_strategy_factory(BuyAndHold, A, config.risk_a, trade_start_ns=int(start.value))
    r = run_engine(replace(base, strategy_factory=factory, strategy_label="bh-warm"))
    # one closed bar per data bar: quotes sit strictly inside their bar (simulator v2)
    assert r.decisions["WARMUP"] == 400
    assert r.metrics is not None and r.metrics.period_start_ns >= start.value
    assert r.orders >= 1


def test_multi_cycle_run_reconciles_fees_and_ledger(config: DualQuantConfig) -> None:
    r = run(config, "trend_ema")
    assert r.positions > 1  # NETTING open/close cycles are all counted
    assert abs(Decimal(r.ledger_gap)) < Decimal("1e-6")
    assert Decimal(r.commissions) > 0
    assert len(r.equity_curve) > 100 and r.equity_curve[0][1] == pytest.approx(20.0, abs=1e-6)
