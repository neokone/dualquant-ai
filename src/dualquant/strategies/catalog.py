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
    IntradayMomentum,
    MeanReversion,
    RangeBreakout,
    ShortTermReversal,
    SignalModel,
    TimeOfDay,
    TimeSeriesMomentum,
    TrendMomentum,
)
from dualquant.strategies.strategy import DualQuantStrategy, DualQuantStrategyConfig


@dataclass(frozen=True, slots=True)
class CatalogEntry:
    hypothesis_id: str
    make_signal: Callable[[], SignalModel]
    # protective stop = stop_atr x ATR(atr_period) bars, pre-registered with the signal
    stop_atr: float = 2.0
    atr_period: int = 14


BASELINES = ("flat", "buy_and_hold")

CATALOG: dict[str, CatalogEntry] = {
    "flat": CatalogEntry("H-BASELINES", FlatBaseline),
    "buy_and_hold": CatalogEntry("H-BASELINES", BuyAndHold),
    "trend_ema": CatalogEntry("H-TREND_EMA", lambda: TrendMomentum(10, 30)),
    "range_breakout": CatalogEntry("H-RANGE_BREAKOUT", lambda: RangeBreakout(20, 10)),
    "mean_reversion_z": CatalogEntry("H-MEAN_REVERSION_Z", lambda: MeanReversion(30, 2.0, 0.5)),
}

# Hourly-bar research catalogue (docs/research/RND_HOURLY.md). Every parameter is fixed here,
# before any run, with its source; hourly ATR(24) stops sized to the holding horizon.


def _daily(hypothesis_id: str, make: Callable[[], SignalModel]) -> CatalogEntry:
    """Multi-day holds: stop at 12 hourly ATR(24), about two daily ranges."""
    return CatalogEntry(hypothesis_id, make, stop_atr=12.0, atr_period=24)


def _hourly(hypothesis_id: str, make: Callable[[], SignalModel]) -> CatalogEntry:
    """Holds of a few hours: stop at 4 hourly ATR(24)."""
    return CatalogEntry(hypothesis_id, make, stop_atr=4.0, atr_period=24)


RND_BASELINES = ("flat", "buy_and_hold_h")

RND_CATALOG: dict[str, CatalogEntry] = {
    "flat": CatalogEntry("H-RND_BASELINES", FlatBaseline),
    "buy_and_hold_h": _daily("H-RND_BASELINES", BuyAndHold),
    "tsmom_1w_long": _daily("H-TSMOM", lambda: TimeSeriesMomentum(168, False)),
    "tsmom_1w_ls": _daily("H-TSMOM", lambda: TimeSeriesMomentum(168, True)),
    "tsmom_4w_long": _daily("H-TSMOM", lambda: TimeSeriesMomentum(672, False)),
    "tsmom_4w_ls": _daily("H-TSMOM", lambda: TimeSeriesMomentum(672, True)),
    "intraday_mom": _hourly("H-INTRADAY_MOM", lambda: IntradayMomentum(True)),
    "tod_21_23": _hourly("H-TIME_OF_DAY", lambda: TimeOfDay(21, 23)),
    "reversal_1h_long": _hourly("H-ST_REVERSAL", lambda: ShortTermReversal(1, 3.0, False)),
    "reversal_1h_ls": _hourly("H-ST_REVERSAL", lambda: ShortTermReversal(1, 3.0, True)),
    "reversal_4h_long": _hourly("H-ST_REVERSAL", lambda: ShortTermReversal(4, 2.0, False)),
    "reversal_4h_ls": _hourly("H-ST_REVERSAL", lambda: ShortTermReversal(4, 2.0, True)),
}

# Cross-asset replication (research/hypotheses/H-TSMOM_XASSET.yaml): the BTC four-week rules,
# parameters unchanged, plus the same baselines. Kept apart so the hourly R&D plan is unchanged.
XASSET_CATALOG: dict[str, CatalogEntry] = {
    "flat": RND_CATALOG["flat"],
    "buy_and_hold_h": RND_CATALOG["buy_and_hold_h"],
    "xa_tsmom_4w_long": _daily("H-TSMOM_XASSET", lambda: TimeSeriesMomentum(672, False)),
    "xa_tsmom_4w_ls": _daily("H-TSMOM_XASSET", lambda: TimeSeriesMomentum(672, True)),
}


def signal_strategy_factory(  # type: ignore[no-untyped-def]
    make_signal: Callable[[], SignalModel],
    engine_id: EngineId,
    limits: RiskLimits,
    trade_start_ns: int = 0,
    *,
    stop_atr: float = 2.0,
    atr_period: int = 14,
    risk_engine: Callable[[EngineId, RiskLimits], RiskEngine] = RiskEngine,
):
    """A fresh signal and a fresh risk engine for every run: no state crosses runs.

    ``risk_engine`` may be ``DualRiskEngine`` (Python reference plus the native Rust check)."""

    def make(instrument_id: InstrumentId, bar_type: BarType) -> DualQuantStrategy:
        config = DualQuantStrategyConfig(
            instrument_id=instrument_id,
            bar_type=bar_type,
            trade_start_ns=trade_start_ns,
            stop_atr=stop_atr,
            atr_period=atr_period,
        )
        return DualQuantStrategy(config, make_signal(), risk_engine(engine_id, limits), engine_id)

    return make


def strategy_factory(name: str, engine_id: EngineId, limits: RiskLimits):  # type: ignore[no-untyped-def]
    return signal_strategy_factory(CATALOG[name].make_signal, engine_id, limits)
