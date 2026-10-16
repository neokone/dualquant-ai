from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pandas as pd
from nautilus_trader.examples.strategies.ema_cross import EMACross, EMACrossConfig
from nautilus_trader.model.data import BarType
from nautilus_trader.model.identifiers import InstrumentId

from dualquant.common.deterministic import SeedRegistry
from dualquant.common.events import EngineId
from dualquant.data.synthetic import random_walk_bars
from dualquant.engines.order_gate import MarginGateMixin
from dualquant.engines.runner import EngineRunSpec
from dualquant.instruments.specs import InstrumentSpec, load_spec
from dualquant.simulation.costs import CostScenario

ROOT = Path(__file__).resolve().parents[1]
SPECS = {
    EngineId.ENGINE_A_CRYPTO: ROOT / "config/instruments/engine_a_mexc_btc_usdt_perp.yaml",
    EngineId.ENGINE_B_GOLD: ROOT / "config/instruments/engine_b_xauusd_cfd.yaml",
}
PRICE = {EngineId.ENGINE_A_CRYPTO: 60_000.0, EngineId.ENGINE_B_GOLD: 2_000.0}
SIZE = {EngineId.ENGINE_A_CRYPTO: "10", EngineId.ENGINE_B_GOLD: "1"}


def spec(engine: EngineId) -> InstrumentSpec:
    return load_spec(SPECS[engine])


class GuardedEMACross(MarginGateMixin, EMACross):
    pass


def ema_factory(size: str):  # type: ignore[no-untyped-def]
    """Order generator for engine tests only (Nautilus example strategy, not a candidate)."""

    def make(iid: InstrumentId, bar_type: BarType) -> EMACross:
        return GuardedEMACross(
            EMACrossConfig(
                instrument_id=iid,
                bar_type=bar_type,
                trade_size=Decimal(size),
                fast_ema_period=10,
                slow_ema_period=20,
            )
        )

    return make


def run_spec(
    engine: EngineId,
    *,
    periods: int = 1000,
    scenario: CostScenario = CostScenario.BASE,
    capital: str = "1000",
    seed: int = 7,
    bars: pd.DataFrame | None = None,
) -> EngineRunSpec:
    if bars is None:
        bars = random_walk_bars(
            SeedRegistry(1),
            engine,
            start="2024-01-01",
            periods=periods,
            freq="1min",
            start_price=PRICE[engine],
            vol_per_bar=0.001,
        )
    return EngineRunSpec(
        engine,
        spec(engine),
        bars,
        pd.Timedelta(minutes=1),
        Decimal(capital),
        scenario,
        seed,
        100_000_000,
        ema_factory(SIZE[engine]),
        "EMACross(10,20)",
    )
