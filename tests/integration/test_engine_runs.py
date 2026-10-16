from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

import pytest

from dualquant.common.errors import ConfigurationError
from dualquant.common.events import EngineId
from dualquant.engines.runner import run_engine
from dualquant.simulation.costs import CostScenario
from tests.engines_helpers import run_spec, spec

A, B = EngineId.ENGINE_A_CRYPTO, EngineId.ENGINE_B_GOLD


@pytest.mark.parametrize("engine", [A, B])
def test_run_is_deterministic_and_accounted(engine: EngineId) -> None:
    first, second = run_engine(run_spec(engine)), run_engine(run_spec(engine))
    assert first == second
    assert first.fills > 0 and first.synthetic
    assert not any(k.startswith("GATE_ERROR") for k in first.gate_refusals)
    net = Decimal(first.net_pnl)
    assert Decimal(first.final_equity) - Decimal(first.starting_capital) == net
    assert Decimal(first.trading_pnl) - Decimal(first.commissions) - Decimal(first.carry) == net
    assert any(f.startswith("SYNTHETIC_DATA") for f in first.validation_flags)
    assert any(f.startswith("SPEC_ASSUMPTION") for f in first.validation_flags)


def test_seed_changes_stochastic_slippage_only_through_recorded_seed() -> None:
    a = run_engine(run_spec(A, seed=7))
    b = run_engine(run_spec(A, seed=8))
    assert a.seeds != b.seeds and a.run_id != b.run_id


@pytest.mark.parametrize("engine", [A, B])
def test_cost_scenarios_never_reduce_costs(engine: EngineId) -> None:
    reports = {sc: run_engine(run_spec(engine, scenario=sc)) for sc in CostScenario}
    base, deg, stress = (reports[s] for s in CostScenario)
    for lo, hi in ((base, deg), (deg, stress)):
        assert Decimal(hi.spread_cost_estimate) >= Decimal(lo.spread_cost_estimate)
        assert Decimal(hi.commissions) >= Decimal(lo.commissions)


def test_gold_with_20_usd_cannot_open_minimum_lot() -> None:
    """Feasibility finding: 0.01 lot (1 oz ~ 2000 USD) at 5% margin needs ~100 USD of margin."""
    report = run_engine(run_spec(B, capital="20"))
    assert report.fills == 0 and report.orders == 0
    assert report.gate_refusals.get("GATE_MARGIN_INSUFFICIENT", 0) > 0
    assert Decimal(report.net_pnl) == 0


def test_unguarded_strategy_refused() -> None:
    from nautilus_trader.examples.strategies.ema_cross import EMACross, EMACrossConfig

    def raw(iid, bt):  # type: ignore[no-untyped-def]
        return EMACross(
            EMACrossConfig(
                instrument_id=iid, bar_type=bt, trade_size=Decimal(1), fast_ema_period=10, slow_ema_period=20
            )
        )

    with pytest.raises(ConfigurationError, match="STRATEGY_UNGUARDED"):
        run_engine(replace(run_spec(B), strategy_factory=raw))


def test_wrong_engine_spec_refused() -> None:
    bad = replace(run_spec(A), spec=spec(B))
    with pytest.raises(ConfigurationError, match="ENGINE_SPEC_MISMATCH"):
        run_engine(bad)
