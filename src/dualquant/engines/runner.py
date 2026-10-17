"""Isolated engine runs on Nautilus Trader (spec §3.3, §9.1, §23 Phase 4).

Each call builds a fresh ``BacktestEngine`` with its own trader id, venue, account, cache and
carry module: no business state can leak between Engine A and Engine B, or between runs.
The report separates gross trading PnL, commissions, carry and net PnL (spec §10) and lists
every assumption that degrades the validation status.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from decimal import Decimal

import pandas as pd
from nautilus_trader.backtest.engine import BacktestEngine, BacktestEngineConfig
from nautilus_trader.backtest.models import FillModel, LatencyModel
from nautilus_trader.config import LoggingConfig, RiskEngineConfig
from nautilus_trader.model.currencies import Currency
from nautilus_trader.model.data import BarType
from nautilus_trader.model.enums import AccountType, OmsType
from nautilus_trader.model.events import OrderFilled
from nautilus_trader.model.identifiers import InstrumentId, TraderId, Venue
from nautilus_trader.model.instruments import Instrument
from nautilus_trader.model.objects import Money
from nautilus_trader.trading.strategy import Strategy

import dualquant
from dualquant.common.deterministic import SeedRegistry
from dualquant.common.errors import ConfigurationError, SystemFailure
from dualquant.common.events import EngineId
from dualquant.database.store import content_hash
from dualquant.engines.order_gate import MarginGateMixin
from dualquant.instruments.nautilus_factory import build_instrument, venue_quantity_factor
from dualquant.instruments.specs import InstrumentKind, InstrumentSpec
from dualquant.simulation.carry import CarryCostModule, CarrySchedule
from dualquant.simulation.costs import SCENARIOS, CostScenario
from dualquant.simulation.market_data import PATH_RULE, bars_to_quotes
from dualquant.statistics.metrics import Metrics, compute_metrics

StrategyFactory = Callable[[InstrumentId, BarType], Strategy]


@dataclass(frozen=True, slots=True)
class EngineRunSpec:
    engine_id: EngineId
    spec: InstrumentSpec
    bars: pd.DataFrame
    bar_freq: pd.Timedelta
    starting_capital: Decimal
    scenario: CostScenario
    root_seed: int
    base_latency_ns: int
    strategy_factory: StrategyFactory
    strategy_label: str
    periods_per_year: float | None = None  # default: 24/7 calendar, 525_600 / bar minutes
    # observed funding (settlement ns, rate) replacing the spec's constant carry rates
    funding: tuple[tuple[int, Decimal], ...] = ()


@dataclass(frozen=True, slots=True)
class EngineRunReport:
    run_id: str
    engine_id: str
    instrument_id: str
    scenario: str
    synthetic: bool
    bars: int
    quotes: int
    orders: int
    fills: int
    positions: int
    starting_capital: str
    final_equity: str
    net_pnl: str
    trading_pnl: str
    spread_cost_estimate: str
    gross_pnl_at_mid_estimate: str
    commissions: str
    carry: str
    fills_digest: str
    ledger_gap: str
    gate_refusals: dict[str, int]
    decisions: dict[str, int]
    metrics: Metrics | None
    validation_flags: tuple[str, ...]
    seeds: dict[str, int] = field(default_factory=dict)
    # mark-to-market equity at each traded bar close (ns, USD); input of Phase 7 statistics
    equity_curve: tuple[tuple[int, float], ...] = ()

    def to_json(self) -> str:
        return json.dumps(asdict(self), sort_keys=True)


def _run_id(run: EngineRunSpec) -> str:
    body = {
        "engine": run.engine_id,
        "spec": run.spec.model_dump(mode="json"),
        "data": content_hash(run.bars),
        "capital": str(run.starting_capital),
        "scenario": run.scenario,
        "seed": run.root_seed,
        "latency": run.base_latency_ns,
        "strategy": run.strategy_label,
        "dualquant": dualquant.__version__,
    }
    if run.funding:
        body["funding"] = hashlib.sha256(repr(run.funding).encode()).hexdigest()
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()[:24]


def _validate(run: EngineRunSpec) -> int:
    spec = run.spec
    if spec.engine_id is not run.engine_id:
        raise ConfigurationError(
            "ENGINE_SPEC_MISMATCH", f"{spec.instrument_id} is not an {run.engine_id} instrument"
        )
    spec.require("typical_spread_ticks", "carry_interval_hours", "carry_rate_long", "carry_rate_short")
    minute = pd.Timedelta(minutes=1)
    if run.bar_freq < minute or run.bar_freq % minute != pd.Timedelta(0):
        raise ConfigurationError(
            "BAR_FREQ_UNSUPPORTED", f"bar frequency {run.bar_freq} must be whole minutes"
        )
    return int(run.bar_freq / minute)


def _instrument(spec: InstrumentSpec, fee_multiplier: Decimal) -> Instrument:
    if fee_multiplier == 1:
        return build_instrument(spec)
    scaled = {
        "maker_fee": (spec.maker_fee or Decimal(0)) * fee_multiplier,
        "taker_fee": (spec.taker_fee or Decimal(0)) * fee_multiplier,
    }
    return build_instrument(spec.model_copy(update=scaled))


def _carry_module(
    spec: InstrumentSpec,
    instrument: Instrument,
    value_multiplier: Decimal,
    scale: Decimal,
    funding: tuple[tuple[int, Decimal], ...] = (),
) -> CarryCostModule:
    assert spec.carry_interval_hours is not None
    assert spec.carry_rate_long is not None and spec.carry_rate_short is not None
    schedule = CarrySchedule(
        instrument_id=str(instrument.id),
        interval_hours=spec.carry_interval_hours,
        anchor_hour_utc=spec.carry_anchor_hour_utc,
        rate_long=spec.carry_rate_long,
        rate_short=spec.carry_rate_short,
        multiplier=value_multiplier,
        currency=spec.settlement_currency,
        triple_weekday=spec.triple_carry_weekday,
        rate_series=funding,
    )
    return CarryCostModule([schedule], scale=scale)


def _fills_digest(fills: pd.DataFrame) -> str:
    if not len(fills):
        return "none"
    body = fills[["side", "filled_qty", "avg_px"]].astype(str).to_csv().encode()
    return hashlib.sha256(body).hexdigest()[:16]


def _metrics(strategy: Strategy, run: EngineRunSpec, minutes: int, exposed_s: float) -> Metrics | None:
    curve = getattr(strategy, "equity_curve", None)
    if not curve or len(curve) < 2:
        return None
    trades = [t.realized_pnl for t in getattr(strategy, "trades", [])]
    ppy = run.periods_per_year or 525_600 / minutes
    return compute_metrics(curve, trades, exposed_s, ppy)


LEDGER_TOLERANCE = Decimal("1e-6")  # carry is booked at currency precision (8 dp for USDT)


def _reconcile(gap: Decimal, position_fees: Decimal, fill_fees: Decimal, capital: Decimal) -> None:
    """Fail closed when the account, the positions and the carry ledger disagree (spec §23 Phase 7)."""
    tol = LEDGER_TOLERANCE * max(Decimal(1), capital / 1000)
    if abs(gap) > tol:
        raise SystemFailure("LEDGER_MISMATCH", f"net PnL differs from positions + carry by {gap}")
    if abs(position_fees - fill_fees) > tol:
        raise SystemFailure("FEE_MISMATCH", f"position fees {position_fees} != fill fees {fill_fees}")


def run_engine(run: EngineRunSpec) -> EngineRunReport:  # noqa: PLR0915 (linear assembly of one run)
    minutes = _validate(run)
    spec = run.spec
    assert spec.typical_spread_ticks is not None and spec.tick_size is not None
    assert spec.contract_size is not None
    mult = SCENARIOS[run.scenario]
    seeds = SeedRegistry(run.root_seed)
    run_id = _run_id(run)
    instrument = _instrument(spec, mult.fees)
    venue = Venue(spec.venue)
    currency = Currency.from_str(spec.settlement_currency)
    # crypto venue quantity is in contracts; gold venue quantity is already in ounces
    value_multiplier = spec.contract_size if spec.kind is InstrumentKind.CRYPTO_PERPETUAL else Decimal(1)
    carry = _carry_module(spec, instrument, value_multiplier, mult.carry, run.funding)
    spread = spec.typical_spread_ticks * spec.tick_size * mult.spread
    quotes = bars_to_quotes(run.bars, instrument, spread, Decimal(1_000_000), run.bar_freq)
    bar_type = BarType.from_str(f"{instrument.id}-{minutes}-MINUTE-MID-INTERNAL")
    strategy = run.strategy_factory(instrument.id, bar_type)
    if not isinstance(strategy, MarginGateMixin):
        raise ConfigurationError("STRATEGY_UNGUARDED", "strategies must submit through MarginGateMixin")

    engine = BacktestEngine(
        BacktestEngineConfig(
            trader_id=TraderId(f"{run.engine_id.replace('_', '')}-{run_id[:8]}"),
            logging=LoggingConfig(log_level="ERROR", bypass_logging=True),
            risk_engine=RiskEngineConfig(bypass=False),
        )
    )
    try:
        engine.add_venue(
            venue=venue,
            oms_type=OmsType.NETTING,
            account_type=AccountType.MARGIN,
            base_currency=currency,
            starting_balances=[Money(run.starting_capital, currency)],
            # Nautilus divides margin_init by the account leverage (default 10). The spec's
            # margin_init already encodes the venue leverage, so leverage must be 1 here.
            default_leverage=Decimal(1),
            fill_model=FillModel(
                prob_fill_on_limit=0.5,
                prob_slippage=float(mult.slippage_probability),
                random_seed=seeds.seed_for("fill_model") % (2**31),
            ),
            latency_model=LatencyModel(base_latency_nanos=int(run.base_latency_ns * mult.latency)),
            modules=[carry],
            bar_execution=False,
        )
        engine.add_instrument(instrument)
        engine.add_data(quotes)
        engine.add_strategy(strategy)
        engine.run()
        account = engine.portfolio.account(venue)
        if account is None:
            raise SystemFailure("NO_ACCOUNT", f"no account for venue {venue} after run")
        orders = engine.cache.orders()
        fills = engine.trader.generate_order_fills_report()
        positions = engine.cache.positions()
        # NETTING reuses one position id: earlier open/close cycles live in position snapshots
        cycles = [*engine.cache.position_snapshots(), *positions]
        commissions = sum((m.as_decimal() for p in cycles for m in p.commissions()), Decimal(0))
        fill_commissions = sum(
            (e.commission.as_decimal() for o in orders for e in o.events if isinstance(e, OrderFilled)),
            Decimal(0),
        )
        open_pnl = engine.portfolio.unrealized_pnl(instrument.id)
        unrealized = open_pnl.as_decimal() if open_pnl is not None else Decimal(0)
        final_equity = account.balance_total(currency).as_decimal() + unrealized
        net = final_equity - run.starting_capital
        carry_total = carry.total()
        filled_venue_qty = sum((o.filled_qty.as_decimal() for o in orders), Decimal(0))
        digest = _fills_digest(fills)
        end_ns = int(run.bars.index[-1].value) + int(run.bar_freq.value)
        exposed_s = sum(((p.ts_closed if p.is_closed else end_ns) - p.ts_opened) / 1e9 for p in cycles)
        realized = sum(
            (p.realized_pnl.as_decimal() for p in cycles if p.realized_pnl is not None), Decimal(0)
        )
    finally:
        engine.dispose()

    ledger_gap = net - (realized + unrealized - carry_total)
    _reconcile(ledger_gap, commissions, fill_commissions, run.starting_capital)
    half_spread = max(spec.tick_size, spread / 2)
    spread_cost = filled_venue_qty * half_spread * value_multiplier
    trading_pnl = net + commissions + carry_total
    flags = ["INTRABAR_PATH_ASSUMED: " + PATH_RULE, "SLIPPAGE_INCLUDED_IN_TRADING_PNL"]
    flags += [f"SPEC_ASSUMPTION:{f}" for f in spec.assumptions()]
    data_start = run.bars.index[0].date()
    if spec.effective_date > data_start:
        flags.append(
            f"SPEC_APPLIED_RETROACTIVELY: spec observed {spec.effective_date}, data from {data_start}"
        )
    flags.append("FUNDING: observed series" if run.funding else "FUNDING/SWAP: constant spec rates")
    synthetic = bool(run.bars.attrs.get("synthetic", False))
    if synthetic:
        flags.append("SYNTHETIC_DATA: software test only, no market claim")
    if venue_quantity_factor(spec) != 1:
        flags.append(f"VENUE_QTY_UNIT: 1 {spec.quantity_unit} = {venue_quantity_factor(spec)} venue units")
    return EngineRunReport(
        run_id=run_id,
        engine_id=run.engine_id,
        instrument_id=str(instrument.id),
        scenario=run.scenario,
        synthetic=synthetic,
        bars=len(run.bars),
        quotes=len(quotes),
        orders=len(orders),
        fills=len(fills),
        positions=len(cycles),
        starting_capital=str(run.starting_capital),
        final_equity=str(final_equity),
        net_pnl=str(net),
        trading_pnl=str(trading_pnl),
        spread_cost_estimate=str(spread_cost),
        gross_pnl_at_mid_estimate=str(trading_pnl + spread_cost),
        commissions=str(commissions),
        carry=str(carry_total),
        fills_digest=digest,
        ledger_gap=str(ledger_gap),
        gate_refusals=dict(sorted(getattr(strategy, "gate_refusals", {}).items())),
        decisions=dict(sorted(getattr(strategy, "decisions", {}).items())),
        metrics=_metrics(strategy, run, minutes, exposed_s),
        validation_flags=tuple(flags),
        seeds=seeds.manifest(),
        equity_curve=tuple((int(t), float(v)) for t, v in getattr(strategy, "equity_curve", [])),
    )
