"""Pre-submission margin gate for Nautilus strategies.

Finding (Phase 4, Nautilus 1.231): the simulated exchange fills a market order even when the
free balance does not cover the initial margin; it only caps the locked amount at the balance.
A strategy could therefore trade sizes its capital cannot carry. Every DualQuant strategy
submits through this gate, which refuses (fail-closed) any exposure-increasing order whose
initial margin exceeds the free balance.
"""

from __future__ import annotations

from collections import Counter
from decimal import Decimal
from typing import Any

from nautilus_trader.model.enums import OrderSide
from nautilus_trader.model.orders import Order


class MarginGateMixin:
    """Mix in *before* a Nautilus ``Strategy`` subclass: ``class S(MarginGateMixin, Base)``."""

    gate_refusals: Counter[str]

    def submit_order(self, order: Order, *args: Any, **kwargs: Any) -> None:
        if not hasattr(self, "gate_refusals"):
            self.gate_refusals = Counter()
        reason = self._gate_reason(order)
        if reason is not None:
            self.gate_refusals[reason] += 1
            self.log.warning(f"order refused by margin gate: {reason}")  # type: ignore[attr-defined]
            return
        super().submit_order(order, *args, **kwargs)  # type: ignore[misc]

    def _gate_reason(self, order: Order) -> str | None:  # noqa: PLR0911 (ordered guards)
        try:
            cache = self.cache  # type: ignore[attr-defined]
            portfolio = self.portfolio  # type: ignore[attr-defined]
            instrument = cache.instrument(order.instrument_id)
            if instrument is None:
                return "GATE_UNKNOWN_INSTRUMENT"
            if order.is_reduce_only:
                return None  # can only reduce exposure (venue enforces reduce-only)
            net = portfolio.net_position(order.instrument_id)
            qty = order.quantity.as_decimal()
            signed = qty if order.side == OrderSide.BUY else -qty
            if net != 0 and (net > 0) != (signed > 0):
                if qty <= abs(net):
                    return None  # reduces exposure: always allowed
                qty -= abs(net)  # only the part that opens the opposite exposure needs margin
            quote = cache.quote_tick(order.instrument_id)
            if quote is None:
                return "GATE_NO_PRICE"
            price = (quote.ask_price if order.side == OrderSide.BUY else quote.bid_price).as_decimal()
            margin_init = instrument.margin_init
            if margin_init is None or margin_init <= 0:
                return "GATE_UNKNOWN_MARGIN"
            account = portfolio.account(order.instrument_id.venue)
            if account is None:
                return "GATE_NO_ACCOUNT"
            free = account.balance_free(instrument.get_settlement_currency())
            if free is None:
                return "GATE_NO_BALANCE"
            required = qty * price * instrument.multiplier.as_decimal() * Decimal(str(margin_init))
            if required > free.as_decimal():
                return "GATE_MARGIN_INSUFFICIENT"
            return None
        except Exception as exc:  # fail closed
            return f"GATE_ERROR:{type(exc).__name__}"
