"""Pre-registered strategy catalogue: fixed parameters chosen *before* any test (spec §11.3, §12)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from nautilus_trader.model.data import BarType
from nautilus_trader.model.identifiers import InstrumentId

from dualquant.common.events import EngineId
from dualquant.config.models import RiskLimits
from dualquant.risk.risk_engine import RiskEngine
from dualquant.strategies.signals import (
    BuyAndHold,
    FlatBaseline,
    MeanReversion,
    RangeBreakout,
    SignalModel,
    TrendMomentum,
)
from dualquant.strategies.strategy import DualQuantStrategy, DualQuantStrategyConfig


@dataclass(frozen=True, slots=True)
class CatalogEntry:
    hypothesis_id: str
    make_signal: Callable[[], SignalModel]


BASELINES = ("flat", "buy_and_hold")

CATALOG: dict[str, CatalogEntry] = {
    "flat": CatalogEntry("H-BASELINES", FlatBaseline),
    "buy_and_hold": CatalogEntry("H-BASELINES", BuyAndHold),
    "trend_ema": CatalogEntry("H-TREND_EMA", lambda: TrendMomentum(10, 30)),
    "range_breakout": CatalogEntry("H-RANGE_BREAKOUT", lambda: RangeBreakout(20, 10)),
    "mean_reversion_z": CatalogEntry("H-MEAN_REVERSION_Z", lambda: MeanReversion(30, 2.0, 0.5)),
}


def strategy_factory(name: str, engine_id: EngineId, limits: RiskLimits):  # type: ignore[no-untyped-def]
    entry = CATALOG[name]

    def make(instrument_id: InstrumentId, bar_type: BarType) -> DualQuantStrategy:
        config = DualQuantStrategyConfig(instrument_id=instrument_id, bar_type=bar_type)
        return DualQuantStrategy(config, entry.make_signal(), RiskEngine(engine_id, limits), engine_id)

    return make
