"""DualQuant Nautilus strategy: signal → stop → risk sizing → independent risk check → orders.

Order of operations on each closed bar (spec §9.2): update features/signal from the bar,
mark equity, then decide. Entries always carry a protective stop-market order placed once the
entry fills; the stop is part of the exit scenario the risk engine checks (spec §6.2, §15).
Every exposure-increasing order passes the DualQuant ``RiskEngine`` *and* the margin gate.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal
from typing import Any

import pandas as pd
from nautilus_trader.config import StrategyConfig
from nautilus_trader.model.data import Bar, BarType
from nautilus_trader.model.enums import OrderSide
from nautilus_trader.model.events import OrderCanceled, OrderFilled, OrderRejected, PositionClosed
from nautilus_trader.model.identifiers import InstrumentId
from nautilus_trader.model.instruments import Instrument
from nautilus_trader.trading.strategy import Strategy

from dualquant.common.events import EngineId, Side
from dualquant.engines.order_gate import MarginGateMixin
from dualquant.features.indicators import ATR
from dualquant.risk.kill_switch import RejectWindow
from dualquant.risk.risk_engine import AccountState, OrderIntent, RiskEngine
from dualquant.strategies.signals import BarView, SignalModel

NOTIONAL_HEADROOM = Decimal("0.99")  # room for the move between the decision close and the fill


class DualQuantStrategyConfig(StrategyConfig, frozen=True):  # type: ignore[misc,call-arg]
    instrument_id: InstrumentId
    bar_type: BarType
    atr_period: int = 14
    stop_atr: float = 2.0
    risk_fraction: float = 0.9  # share of the protected per-position limit actually used
    # bars strictly before this time only warm up features and signal: no order, no equity point
    trade_start_ns: int = 0


@dataclass(frozen=True, slots=True)
class ClosedTrade:
    opened_ns: int
    closed_ns: int
    realized_pnl: Decimal


class DualQuantStrategy(MarginGateMixin, Strategy):  # type: ignore[misc]
    def __init__(
        self, config: DualQuantStrategyConfig, signal: SignalModel, risk: RiskEngine, engine_id: EngineId
    ) -> None:
        super().__init__(config)
        if not 0 < config.risk_fraction <= 1 or config.stop_atr <= 0:
            raise ValueError("risk_fraction must be in (0, 1] and stop_atr positive")
        self.signal = signal
        self.risk = risk
        self.engine_id = engine_id
        self.atr = ATR(config.atr_period)
        self.instrument: Instrument | None = None
        self.equity_curve: list[tuple[int, Decimal]] = []
        self.trades: list[ClosedTrade] = []
        self.decisions: Counter[str] = Counter()
        self._day: int | None = None
        self._start_of_day = Decimal(0)
        self._peak = Decimal(0)
        self._losses = 0
        self._pending_stop: dict[str, Decimal] = {}
        # set by a paper/shadow runner when its data is late or discontinuous: no new entry is
        # allowed (exits, flatten and protective stops still work); never set in a backtest
        self.entries_blocked: str | None = None
        # one-shot request from a tripped kill switch whose policy is FLATTEN (paper/live loop)
        self.flatten_requested: str | None = None
        lim = risk.limits
        self._rejects = RejectWindow(lim.max_order_rejects, lim.reject_window_ns)
        # set when venue rejections exceed the protected rate: no new entry for the rest of the run
        self.reject_halt: str | None = None

    # -- lifecycle ---------------------------------------------------------------------------
    def on_start(self) -> None:
        self.instrument = self.cache.instrument(self.config.instrument_id)
        if self.instrument is None:
            self.log.error("instrument not found")
            self.stop()
            return
        self.subscribe_bars(self.config.bar_type)

    def on_stop(self) -> None:
        self.cancel_all_orders(self.config.instrument_id)
        self.close_all_positions(self.config.instrument_id)

    @property
    def start_of_day_equity(self) -> Decimal:
        """Equity at the first decision of the current UTC day (0 before trading starts)."""
        return self._start_of_day

    # -- helpers -----------------------------------------------------------------------------
    def _equity(self) -> Decimal:
        account = self.portfolio.account(self.config.instrument_id.venue)
        assert self.instrument is not None and account is not None
        balance: Decimal = account.balance_total(self.instrument.get_settlement_currency()).as_decimal()
        upnl = self.portfolio.unrealized_pnl(self.config.instrument_id)
        return balance + (upnl.as_decimal() if upnl is not None else Decimal(0))

    def _net(self) -> Decimal:
        return Decimal(str(self.portfolio.net_position(self.config.instrument_id)))

    def _book_mid(self) -> Decimal | None:
        """Mid of the latest quote: the collar's reference, independent of the bar used for sizing."""
        quote = self.cache.quote_tick(self.config.instrument_id)
        if quote is None:
            return None
        bid: Decimal = quote.bid_price.as_decimal()
        ask: Decimal = quote.ask_price.as_decimal()
        return (bid + ask) / 2

    def _account_state(self, equity: Decimal, price: Decimal, bar_ts: int) -> AccountState:
        assert self.instrument is not None
        mult = self.instrument.multiplier.as_decimal()
        net = self._net()
        return AccountState(
            engine_id=self.engine_id,
            equity=equity,
            start_of_day_equity=self._start_of_day,
            peak_equity=self._peak,
            open_positions=0 if net == 0 else 1,
            gross_notional=abs(net) * price * mult,
            consecutive_losses=self._losses,
            last_data_available_ns=bar_ts,
        )

    # -- events ------------------------------------------------------------------------------
    def on_bar(self, bar: Bar) -> None:
        assert self.instrument is not None
        view = BarView(float(bar.open), float(bar.high), float(bar.low), float(bar.close), bar.ts_event)
        self.atr.update(view.high, view.low, view.close)
        target = self.signal.update(view)
        if bar.ts_event < self.config.trade_start_ns:
            self.decisions["WARMUP"] += 1
            return
        equity = self._equity()
        day = pd.Timestamp(bar.ts_event, tz="UTC").toordinal()
        if day != self._day:
            self._day, self._start_of_day = day, equity
        self._peak = max(self._peak, equity)
        self.equity_curve.append((bar.ts_event, equity))
        if self.flatten_requested is not None:
            reason, self.flatten_requested = self.flatten_requested, None
            if self._net() != 0:
                self.cancel_all_orders(self.config.instrument_id)
                self.close_all_positions(self.config.instrument_id)
                self.decisions[f"FLATTEN:{reason}"] += 1
                return
        if self._net() != 0:
            breach = self.risk.breach(self._account_state(equity, Decimal(str(bar.close)), bar.ts_init))
            if breach is not None:
                self.cancel_all_orders(self.config.instrument_id)
                self.close_all_positions(self.config.instrument_id)
                self.decisions[f"FLATTEN:{breach}"] += 1
                return
        if self.entries_blocked == "KILL_SWITCH":
            self.cancel_open_entries("KILL_SWITCH")
        if target is None:
            self.decisions["INSUFFICIENT_DATA"] += 1
            return
        net = self._net()
        current = 0 if net == 0 else (1 if net > 0 else -1)
        if target == current:
            return
        if current != 0:
            self.cancel_all_orders(self.config.instrument_id)
            self.close_all_positions(self.config.instrument_id)
            self.decisions["EXIT"] += 1
        if target != 0:
            blocked = self.entries_blocked or (self.reject_halt and "REJECT_RATE")
            if blocked:
                self.decisions[f"BLOCKED:{blocked}"] += 1
                return
            self._enter(target, Decimal(str(bar.close)), equity, bar.ts_init)

    def _enter(self, direction: int, close: Decimal, equity: Decimal, bar_ts: int) -> None:
        inst = self.instrument
        assert inst is not None
        atr = self.atr.value
        if atr is None or atr <= 0:
            self.decisions["NO_ATR"] += 1
            return
        tick = inst.price_increment.as_decimal()
        mult = inst.multiplier.as_decimal()
        fee = Decimal(str(inst.taker_fee))
        distance = max(tick, (Decimal(str(atr * self.config.stop_atr)) / tick).to_integral_value() * tick)
        stop = close - distance if direction > 0 else close + distance
        if stop <= 0:
            self.decisions["STOP_INVALID"] += 1
            return
        budget = self.risk.limits.max_risk_per_position * equity * Decimal(str(self.config.risk_fraction))
        per_unit = distance * mult + (close + stop) * mult * fee
        step = inst.size_increment.as_decimal()
        qty = (budget / per_unit / step).to_integral_value(ROUND_DOWN) * step
        # the risk budget is a ceiling, not a target: cap the size to the protected notional and
        # leverage limits instead of proposing an order the risk engine must refuse
        lim = self.risk.limits
        room = min(lim.max_notional_usd, lim.max_leverage * equity - abs(self._net()) * close * mult)
        cap = Decimal(0)
        if room > 0:
            cap = (room * NOTIONAL_HEADROOM / (close * mult) / step).to_integral_value(ROUND_DOWN) * step
        capped = qty > cap
        qty = min(qty, cap)
        if qty < inst.min_quantity.as_decimal():
            self.decisions["SIZE_BELOW_MINIMUM"] += 1
            return
        intent = OrderIntent(
            engine_id=self.engine_id,
            instrument_id=str(inst.id),
            side=Side.BUY if direction > 0 else Side.SELL,
            quantity=qty * mult,
            entry_price=close,
            stop_price=stop,
            fee_rate=fee,
            reference_price=self._book_mid(),
        )
        verdict = self.risk.check(
            intent, self._account_state(equity, close, bar_ts), self.clock.timestamp_ns()
        )
        if not verdict.ok:
            self.decisions[f"REFUSED:{verdict.reason_code}"] += 1
            return
        order = self.order_factory.market(
            self.config.instrument_id,
            OrderSide.BUY if direction > 0 else OrderSide.SELL,
            inst.make_qty(qty),
        )
        self._pending_stop[str(order.client_order_id)] = stop
        self.submit_order(order)
        self.decisions["ENTRY"] += 1
        if capped:
            self.decisions["SIZE_CAPPED"] += 1

    def cancel_open_entries(self, reason: str) -> int:
        """Cancel every working order that would add exposure; reduce-only stops stay in place.

        Called by a tripped kill switch (spec §7.3: cancel open orders, reduce-only mode). A
        cancel can lose the race against a fill already under way at the venue, so the counter
        records requests; positions that do open keep their protective stop."""
        iid = self.config.instrument_id
        orders = [*self.cache.orders_open(instrument_id=iid), *self.cache.orders_inflight(instrument_id=iid)]
        cancelled = 0
        for order in orders:
            if order.is_reduce_only or order.is_closed:
                continue
            # the pending stop is kept until the venue confirms the cancel: if the fill wins the
            # race, the new position still gets its protective stop
            self.cancel_order(order)
            cancelled += 1
        if cancelled:
            self.decisions[f"CANCEL_REQUESTED:{reason}"] += cancelled
        return cancelled

    def on_order_filled(self, event: OrderFilled) -> None:
        stop = self._pending_stop.pop(str(event.client_order_id), None)
        if stop is None or self.instrument is None:
            return
        side = OrderSide.SELL if event.order_side == OrderSide.BUY else OrderSide.BUY
        stop_order = self.order_factory.stop_market(
            self.config.instrument_id,
            side,
            event.last_qty,
            trigger_price=self.instrument.make_price(float(stop)),
            reduce_only=True,
        )
        self.submit_order(stop_order)

    def on_order_canceled(self, event: OrderCanceled) -> None:
        self._pending_stop.pop(str(event.client_order_id), None)

    def on_order_rejected(self, event: OrderRejected) -> None:
        self.decisions["ORDER_REJECTED"] += 1
        self._pending_stop.pop(str(event.client_order_id), None)
        if self._rejects.record(event.ts_event) and self.reject_halt is None:
            self.reject_halt = f"{self._rejects.reason()} (last: {event.reason})"

    def on_position_closed(self, event: PositionClosed) -> None:
        pnl = event.realized_pnl.as_decimal()
        self._losses = self._losses + 1 if pnl < 0 else 0
        self.trades.append(ClosedTrade(event.ts_opened, event.ts_closed, pnl))
        self.cancel_all_orders(self.config.instrument_id)

    def on_reset(self) -> None:  # pragma: no cover - engines are never reused
        raise RuntimeError("DualQuantStrategy instances are single-use")

    def summary(self) -> dict[str, Any]:
        return {
            "decisions": dict(sorted(self.decisions.items())),
            "gate": dict(getattr(self, "gate_refusals", {})),
        }
