"""Order lifecycle of the LIVE service (spec §17.5).

``CREATED -> RISK_APPROVED -> SUBMITTING -> {ACKNOWLEDGED, PARTIALLY_FILLED, FILLED, REJECTED,
CANCELED, EXPIRED} | UNKNOWN_NEEDS_RECONCILIATION``. ``REFUSED`` is added for an order stopped by
a local check before anything was sent. Every transition keeps the local and venue ids, the time,
quantities, average price, fee, reason and account; an impossible transition raises
``OrderStateError`` and the router alerts. Fill quantities can only grow and never exceed the
order quantity: a venue report that contradicts that is an impossible transition too.
"""

from __future__ import annotations

import secrets
import string
from dataclasses import asdict, dataclass, field
from decimal import Decimal
from enum import StrEnum
from typing import Any

from dualquant.common.errors import DualQuantError, ErrorCategory
from dualquant.common.events import Side


class OrderState(StrEnum):
    CREATED = "CREATED"
    RISK_APPROVED = "RISK_APPROVED"
    REFUSED = "REFUSED"
    SUBMITTING = "SUBMITTING"
    ACKNOWLEDGED = "ACKNOWLEDGED"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    FILLED = "FILLED"
    REJECTED = "REJECTED"
    CANCELED = "CANCELED"
    EXPIRED = "EXPIRED"
    UNKNOWN_NEEDS_RECONCILIATION = "UNKNOWN_NEEDS_RECONCILIATION"


TERMINAL = frozenset(
    {OrderState.REFUSED, OrderState.FILLED, OrderState.REJECTED, OrderState.CANCELED, OrderState.EXPIRED}
)
_VENUE_STATES = frozenset(
    {
        OrderState.ACKNOWLEDGED,
        OrderState.PARTIALLY_FILLED,
        OrderState.FILLED,
        OrderState.REJECTED,
        OrderState.CANCELED,
        OrderState.EXPIRED,
    }
)
_U = OrderState.UNKNOWN_NEEDS_RECONCILIATION
ALLOWED: dict[OrderState, frozenset[OrderState]] = {
    OrderState.CREATED: frozenset({OrderState.RISK_APPROVED, OrderState.REFUSED}),
    OrderState.RISK_APPROVED: frozenset({OrderState.SUBMITTING, OrderState.REFUSED}),
    OrderState.SUBMITTING: _VENUE_STATES | {_U},
    OrderState.ACKNOWLEDGED: frozenset(
        {OrderState.PARTIALLY_FILLED, OrderState.FILLED, OrderState.CANCELED, OrderState.EXPIRED, _U}
    ),
    # a further partial fill is a transition to the same state with a larger filled quantity
    OrderState.PARTIALLY_FILLED: frozenset(
        {OrderState.PARTIALLY_FILLED, OrderState.FILLED, OrderState.CANCELED, OrderState.EXPIRED, _U}
    ),
    _U: _VENUE_STATES,
    **{s: frozenset() for s in TERMINAL},
}


class OrderStateError(DualQuantError):
    category = ErrorCategory.RISK


@dataclass(frozen=True, slots=True)
class OrderTransition:
    from_state: OrderState
    to_state: OrderState
    at_ns: int
    reason: str
    venue_order_id: str | None
    filled_qty: str
    avg_price: str | None
    fee: str


@dataclass(slots=True)
class LiveOrder:
    """One order and its full history. Changed only through ``advance``."""

    client_order_id: str
    tenant_id: str
    account_id: str
    venue: str
    instrument_id: str
    side: Side
    quantity: Decimal  # venue units (contracts for swaps, base currency for spot)
    price: Decimal | None  # None for a market order
    order_type: str
    reduce_only: bool
    created_ns: int
    intent_reason: str
    state: OrderState = OrderState.CREATED
    venue_order_id: str | None = None
    filled_qty: Decimal = Decimal(0)
    avg_price: Decimal | None = None
    fee: Decimal = Decimal(0)  # cost paid, positive; a rebate is negative
    sent_ns: int | None = None
    history: list[OrderTransition] = field(default_factory=list)

    @property
    def terminal(self) -> bool:
        return self.state in TERMINAL

    @property
    def open_qty(self) -> Decimal:
        return Decimal(0) if self.terminal else self.quantity - self.filled_qty

    def advance(
        self,
        to: OrderState,
        at_ns: int,
        reason: str,
        *,
        venue_order_id: str | None = None,
        filled_qty: Decimal | None = None,
        avg_price: Decimal | None = None,
        fee: Decimal | None = None,
    ) -> OrderTransition:
        if to not in ALLOWED[self.state]:
            raise OrderStateError(
                "ORDER_TRANSITION_IMPOSSIBLE", f"{self.client_order_id}: {self.state} -> {to}"
            )
        if venue_order_id and self.venue_order_id and venue_order_id != self.venue_order_id:
            raise OrderStateError(
                "ORDER_VENUE_ID_CHANGED",
                f"{self.client_order_id}: venue id {self.venue_order_id} -> {venue_order_id}",
            )
        qty = self.filled_qty if filled_qty is None else filled_qty
        if not qty.is_finite() or qty < self.filled_qty or qty > self.quantity:
            raise OrderStateError(
                "ORDER_FILL_IMPOSSIBLE",
                f"{self.client_order_id}: filled {self.filled_qty} -> {qty} of {self.quantity}",
            )
        if to is OrderState.FILLED and qty != self.quantity:
            raise OrderStateError("ORDER_FILL_IMPOSSIBLE", f"{self.client_order_id}: FILLED with {qty}")
        if to is OrderState.PARTIALLY_FILLED and not Decimal(0) < qty < self.quantity:
            raise OrderStateError("ORDER_FILL_IMPOSSIBLE", f"{self.client_order_id}: partial with {qty}")
        if to is OrderState.PARTIALLY_FILLED and self.state is to and qty == self.filled_qty:
            raise OrderStateError("ORDER_TRANSITION_IMPOSSIBLE", f"{self.client_order_id}: no new fill")
        if to is OrderState.REJECTED and qty > 0:
            raise OrderStateError("ORDER_FILL_IMPOSSIBLE", f"{self.client_order_id}: rejected with fills")
        prev, self.state = self.state, to
        if venue_order_id:
            self.venue_order_id = venue_order_id
        self.filled_qty = qty
        if avg_price is not None:
            self.avg_price = avg_price
        if fee is not None:
            self.fee = fee
        tr = OrderTransition(
            prev,
            to,
            at_ns,
            reason,
            self.venue_order_id,
            str(self.filled_qty),
            None if self.avg_price is None else str(self.avg_price),
            str(self.fee),
        )
        self.history.append(tr)
        return tr

    def record(self) -> dict[str, Any]:
        """Journal body: everything needed to rebuild the order after a restart."""
        return {
            "client_order_id": self.client_order_id,
            "tenant_id": self.tenant_id,
            "account_id": self.account_id,
            "venue": self.venue,
            "instrument_id": self.instrument_id,
            "side": self.side.value,
            "quantity": str(self.quantity),
            "price": None if self.price is None else str(self.price),
            "order_type": self.order_type,
            "reduce_only": self.reduce_only,
            "created_ns": self.created_ns,
            "intent_reason": self.intent_reason,
            "state": self.state.value,
            "venue_order_id": self.venue_order_id,
            "filled_qty": str(self.filled_qty),
            "avg_price": None if self.avg_price is None else str(self.avg_price),
            "fee": str(self.fee),
            "sent_ns": self.sent_ns,
            "last": asdict(self.history[-1]) if self.history else None,
        }

    @classmethod
    def from_record(cls, body: dict[str, Any]) -> LiveOrder:
        order = cls(
            client_order_id=body["client_order_id"],
            tenant_id=body["tenant_id"],
            account_id=body["account_id"],
            venue=body["venue"],
            instrument_id=body["instrument_id"],
            side=Side(body["side"]),
            quantity=Decimal(body["quantity"]),
            price=None if body["price"] is None else Decimal(body["price"]),
            order_type=body["order_type"],
            reduce_only=bool(body["reduce_only"]),
            created_ns=int(body["created_ns"]),
            intent_reason=body["intent_reason"],
            state=OrderState(body["state"]),
            venue_order_id=body["venue_order_id"],
            filled_qty=Decimal(body["filled_qty"]),
            avg_price=None if body["avg_price"] is None else Decimal(body["avg_price"]),
            fee=Decimal(body["fee"]),
            sent_ns=body["sent_ns"],
        )
        if body.get("last"):
            last = dict(body["last"])
            last["from_state"] = OrderState(last["from_state"])
            last["to_state"] = OrderState(last["to_state"])
            order.history.append(OrderTransition(**last))
        return order


_ALNUM = string.ascii_lowercase + string.digits


def _base36(n: int) -> str:
    if n < 0:
        raise ValueError("negative")
    out = ""
    while True:
        n, r = divmod(n, 36)
        out = _ALNUM[r] + out
        if n == 0:
            return out


class ClientOrderIds:
    """Never-reused client order ids: ``dq`` + session nonce + counter, alphanumeric, <= 32 chars.

    OKX enforces ``clOrdId`` uniqueness only among *pending* orders and returns the latest match
    for a reused id, so reuse would make a query after a timeout ambiguous. The nonce combines
    the session start time and 40 random bits; ``used`` (rebuilt from the journal) refuses any
    collision with an id already in the journal.
    """

    MAX_LEN = 32

    def __init__(self, session_start_ns: int, used: set[str] | None = None) -> None:
        self._nonce = _base36(session_start_ns // 1_000_000) + _base36(secrets.randbits(40)).rjust(8, "0")
        self._n = 0
        self.used: set[str] = set() if used is None else set(used)

    def next(self) -> str:
        while True:
            self._n += 1
            cid = f"dq{self._nonce}{_base36(self._n)}"
            if len(cid) > self.MAX_LEN:
                raise OrderStateError(
                    "CLIENT_ID_EXHAUSTED", "client order id space of this session is exhausted"
                )
            if cid not in self.used:
                self.used.add(cid)
                return cid
