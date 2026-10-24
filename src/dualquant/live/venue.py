"""Venue execution adapter contract (spec §0.3, §17.5).

Execution adapters are separate from market-data adapters and expose only what the router needs:
place, query by client id, cancel, open orders, positions and instrument rules. Every failure is
classified, because the router's reaction depends on it:

- ``REJECTED``: the venue answered and refused; nothing is working on the venue;
- ``UNKNOWN_OUTCOME``: the request may or may not have reached the matching engine (timeout,
  dropped connection, 5xx, "request timeout, check the result"); the order must be queried, never
  re-sent;
- ``NOT_FOUND``: the venue says the order does not exist;
- ``RATE_LIMITED`` / ``TRANSIENT``: nothing was done, the caller may retry a *read* later;
- ``AUTH``: key, signature, permission or environment mismatch: stop the session.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from enum import StrEnum
from typing import Protocol

from dualquant.common.errors import DualQuantError, ErrorCategory
from dualquant.common.events import Side
from dualquant.live.modes import Environment
from dualquant.live.orders import OrderState


class VenueErrorKind(StrEnum):
    REJECTED = "REJECTED"
    UNKNOWN_OUTCOME = "UNKNOWN_OUTCOME"
    NOT_FOUND = "NOT_FOUND"
    RATE_LIMITED = "RATE_LIMITED"
    TRANSIENT = "TRANSIENT"
    AUTH = "AUTH"


class VenueError(DualQuantError):
    category = ErrorCategory.EXECUTION

    def __init__(self, kind: VenueErrorKind, venue_code: str, message: str) -> None:
        super().__init__(f"VENUE_{kind.value}", f"{venue_code}: {message}")
        self.kind = kind
        self.venue_code = venue_code


@dataclass(frozen=True, slots=True)
class InstrumentRules:
    instrument_id: str
    tick_size: Decimal
    lot_size: Decimal
    min_size: Decimal
    max_limit_size: Decimal
    contract_value: Decimal  # base units per contract (1 for spot)
    tradable: bool

    def __post_init__(self) -> None:
        for name in ("tick_size", "lot_size", "min_size", "max_limit_size", "contract_value"):
            v = getattr(self, name)
            if not v.is_finite() or v <= 0:
                raise ValueError(f"{self.instrument_id}: {name} must be positive, got {v}")

    def passive_price(self, price: Decimal, side: Side) -> Decimal:
        """Round to the tick away from the market: a buy never pays more, a sell never gets less."""
        rounding = ROUND_FLOOR if side is Side.BUY else ROUND_CEILING
        return (price / self.tick_size).to_integral_value(rounding) * self.tick_size

    def size(self, quantity: Decimal) -> Decimal:
        """Round down to the lot size; never round up an exposure."""
        return (quantity / self.lot_size).to_integral_value(ROUND_FLOOR) * self.lot_size

    def refusal(self, size: Decimal, price: Decimal | None) -> str | None:
        """Why the venue would refuse this order, checked locally first (None when it conforms)."""
        if not self.tradable:
            return "instrument not tradable"
        if size < self.min_size:
            return f"size {size} below minimum {self.min_size}"
        if size % self.lot_size != 0:
            return f"size {size} not a multiple of lot {self.lot_size}"
        if price is not None and size > self.max_limit_size:
            return f"size {size} above max limit size {self.max_limit_size}"
        if price is not None and (price <= 0 or price % self.tick_size != 0):
            return f"price {price} not a positive multiple of tick {self.tick_size}"
        return None


@dataclass(frozen=True, slots=True)
class OrderRequest:
    client_order_id: str
    instrument_id: str
    side: Side
    size: Decimal
    price: Decimal | None
    order_type: str  # "limit" | "post_only" | "ioc" | "fok" | "market"
    reduce_only: bool
    trade_mode: str  # OKX tdMode: "cash" | "cross" | "isolated"
    expires_ns: int  # the venue must discard the request after this time (OKX expTime)


@dataclass(frozen=True, slots=True)
class OrderStatus:
    client_order_id: str
    venue_order_id: str
    instrument_id: str
    state: OrderState
    size: Decimal
    filled_size: Decimal
    avg_price: Decimal | None
    fee: Decimal  # cost paid, positive; a rebate is negative
    fee_currency: str
    updated_ns: int
    venue_state: str


@dataclass(frozen=True, slots=True)
class Position:
    instrument_id: str
    size: Decimal  # signed, venue units
    avg_price: Decimal | None


@dataclass(frozen=True, slots=True)
class Ack:
    client_order_id: str
    venue_order_id: str
    at_ns: int


class VenueAdapter(Protocol):
    venue: str
    environment: Environment

    def place(self, request: OrderRequest) -> Ack: ...

    def get_order(self, instrument_id: str, client_order_id: str) -> OrderStatus: ...

    def cancel(self, instrument_id: str, client_order_id: str) -> None: ...

    def open_orders(self) -> list[OrderStatus]: ...

    def positions(self) -> list[Position]: ...

    def instrument_rules(self, instrument_id: str) -> InstrumentRules: ...

    def server_time_ns(self) -> int: ...
