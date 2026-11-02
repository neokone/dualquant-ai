"""FIX order gateway for Engine B (gold / FX spot): risk-checked orders over a FIX session.

Nothing reaches the session without passing, in this order:

1. the kill switch for this engine, venue and strategy (``blocking``);
2. an ACTIVE session;
3. for an exit (``reduces_exposure``), a quantity no larger than the open position minus the
   exits already working on that side, since the risk engine lets exits through by design;
4. the independent ``RiskEngine`` check;
5. a transport that is simulated: no configuration of this project can enable a real order
   path (spec §16, §23), so a non-simulated transport is refused at construction.

Market-making quotes (``submit_quote``) have no stop, so step 3 is the level-1 inventory guard
instead (``DualMmGuard``: Python reference and Rust, worst-case inventory with every open
quote, size, collar, rate). Its state is rebuilt from execution reports after every report;
``mark`` feeds it the mid and the equity. When the guard's kill switch trips (inventory or
drawdown), the gateway trips the strategy scope, which cancels every working quote.

The gateway tracks every order from its execution reports, cancels working entries when the
kill switch trips (reduce-only stays allowed), trips the venue scope when the session is lost,
and trips it when the venue rejects ``max_order_rejects`` orders within ``reject_window_ns``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import ROUND_FLOOR, ROUND_HALF_EVEN, Decimal
from typing import Any

from dualquant.common.errors import ConfigurationError
from dualquant.common.events import EngineId, Side
from dualquant.common.results import Outcome, Result
from dualquant.fix.codec import FixMessage, MsgType, Tag
from dualquant.fix.session import FixSession, SessionEvent, SessionState, _fix_time
from dualquant.risk.kill_switch import KillSwitch, RejectWindow, Scope
from dualquant.risk.mm_guard import BUY, SELL, DualMmGuard, MmReason
from dualquant.risk.native import Unrepresentable, to_fixed
from dualquant.risk.risk_engine import AccountState, OrderIntent, RiskApproval, RiskEngine

REFUSED = Outcome.ORDER_REFUSED
_OPEN = frozenset({"PENDING_NEW", "NEW", "PARTIALLY_FILLED", "PENDING_CANCEL"})
_STATUS = {
    "0": "NEW",
    "1": "PARTIALLY_FILLED",
    "2": "FILLED",
    "4": "CANCELED",
    "8": "REJECTED",
    "C": "EXPIRED",
}


@dataclass(slots=True)
class GatewayOrder:
    cl_ord_id: str
    side: Side
    quantity: Decimal
    reduces_exposure: bool
    status: str = "PENDING_NEW"
    price: Decimal | None = None
    is_quote: bool = False
    cum_qty: Decimal = Decimal(0)
    avg_px: Decimal = Decimal(0)
    venue_order_id: str | None = None
    fills: list[tuple[Decimal, Decimal]] = field(default_factory=list)  # (qty, price)
    text: str = ""

    @property
    def is_open(self) -> bool:
        return self.status in _OPEN


class FixOrderGateway:
    def __init__(
        self,
        session: FixSession,
        risk: RiskEngine,
        engine_id: EngineId,
        switch: KillSwitch,
        *,
        symbol: str,
        venue: str,
        strategy: str,
        clock_ns: Callable[[], int],
        on_event: Callable[[str, dict[str, Any]], None] | None = None,
        mm_guard: DualMmGuard | None = None,
    ) -> None:
        if not getattr(session.transport, "simulated", False):
            raise ConfigurationError(
                "LIVE_NOT_ENABLED", "only simulated FIX counterparties are allowed (spec §16 gates)"
            )
        self.session, self.risk, self.switch = session, risk, switch
        self.symbol, self.venue, self.strategy, self.clock_ns = symbol, venue, strategy, clock_ns
        self.context = ((Scope.ENGINE, str(engine_id)), (Scope.EXCHANGE, venue), (Scope.STRATEGY, strategy))
        self.on_event = on_event
        self.mm_guard = mm_guard
        self.orders: dict[str, GatewayOrder] = {}
        self.live: dict[str, GatewayOrder] = {}  # orders not in a final state
        self._net = Decimal(0)
        self._rejects = RejectWindow(risk.limits.max_order_rejects, risk.limits.reject_window_ns)
        self._next_id = 0
        session.on_app = self._on_app
        session.on_state = self._on_state
        switch.subscribe(self._on_kill_switch)

    # -- orders --------------------------------------------------------------------------------
    def _id(self, prefix: str) -> str:
        self._next_id += 1
        return f"{prefix}-{self.clock_ns()}-{self._next_id}"

    def submit(
        self, intent: OrderIntent, account: AccountState, *, limit_price: Decimal | None = None
    ) -> Result[RiskApproval]:
        """Risk-check then send one order; returns the risk verdict (refused orders never leave)."""
        now = self.clock_ns()
        if not intent.reduces_exposure:
            trip = self.switch.blocking(self.context)
            if trip is not None:
                return Result.failure(
                    REFUSED, "GATEWAY_KILL_SWITCH", f"{trip.scope}:{trip.key} {trip.reason}"
                )
        if self.session.state is not SessionState.ACTIVE:
            return Result.failure(REFUSED, "GATEWAY_SESSION_NOT_ACTIVE", f"session {self.session.state}")
        if intent.reduces_exposure:
            room = self.reducible(intent.side)
            if intent.quantity > room:
                # an exit skips every limit, so it must never be able to open or flip a position
                return Result.failure(
                    REFUSED, "GATEWAY_REDUCE_EXCEEDS_POSITION", f"{intent.quantity} > reducible {room}"
                )
        verdict = self.risk.check(intent, account, now)
        if not verdict.ok:
            return verdict
        cl_ord_id = self._id("D")
        fields = [
            (Tag.CL_ORD_ID, cl_ord_id),
            (Tag.SYMBOL, self.symbol),
            (Tag.SIDE, "1" if intent.side is Side.BUY else "2"),
            (Tag.ORDER_QTY, format(intent.quantity.normalize(), "f")),
            (Tag.ORD_TYPE, "1" if limit_price is None else "2"),
            (Tag.TIME_IN_FORCE, "3" if limit_price is None else "0"),  # IOC market, DAY limit
            (Tag.TRANSACT_TIME, _fix_time(now)),
        ]
        if limit_price is not None:
            fields.insert(5, (Tag.PRICE, format(limit_price.normalize(), "f")))
        order = GatewayOrder(cl_ord_id, intent.side, intent.quantity, intent.reduces_exposure)
        self.orders[cl_ord_id] = self.live[cl_ord_id] = order
        self.session.send_app(MsgType.NEW_ORDER_SINGLE, fields)
        self._emit("ORDER_SENT", cl_ord_id=cl_ord_id, side=str(intent.side), qty=str(intent.quantity))
        return verdict

    def submit_quote(self, side: Side, quantity: Decimal, price: Decimal) -> Result[MmReason]:
        """Post-only DAY limit quote behind the kill switch, the session and the inventory guard."""
        now = self.clock_ns()
        trip = self.switch.blocking(self.context)
        if trip is not None:
            return Result.failure(REFUSED, "GATEWAY_KILL_SWITCH", f"{trip.scope}:{trip.key} {trip.reason}")
        if self.session.state is not SessionState.ACTIVE:
            return Result.failure(REFUSED, "GATEWAY_SESSION_NOT_ACTIVE", f"session {self.session.state}")
        if self.mm_guard is None:
            return Result.failure(REFUSED, "GATEWAY_NO_MM_GUARD", "quotes need the inventory guard")
        try:
            qty, px = to_fixed(quantity), to_fixed(price)
        except Unrepresentable as exc:
            return Result.failure(REFUSED, "GATEWAY_MM_UNREPRESENTABLE", str(exc))
        reason = self.mm_guard.check(BUY if side is Side.BUY else SELL, px, qty, now)
        if reason is not MmReason.ACCEPTED:
            self._guard_tripped(reason)
            return Result.failure(REFUSED, "GATEWAY_MM_GUARD", reason.name)
        cl_ord_id = self._id("Q")
        fields = [
            (Tag.CL_ORD_ID, cl_ord_id),
            (Tag.SYMBOL, self.symbol),
            (Tag.SIDE, "1" if side is Side.BUY else "2"),
            (Tag.ORDER_QTY, format(quantity.normalize(), "f")),
            (Tag.ORD_TYPE, "2"),
            (Tag.PRICE, format(price.normalize(), "f")),
            (Tag.TIME_IN_FORCE, "0"),
            (Tag.EXEC_INST, "6"),  # participate don't initiate: post-only
            (Tag.TRANSACT_TIME, _fix_time(now)),
        ]
        order = GatewayOrder(cl_ord_id, side, quantity, False, price=price, is_quote=True)
        self.orders[cl_ord_id] = self.live[cl_ord_id] = order
        self.session.send_app(MsgType.NEW_ORDER_SINGLE, fields)
        self._emit("QUOTE_SENT", cl_ord_id=cl_ord_id, side=str(side), qty=str(quantity), price=str(price))
        return Result.success(Outcome.ORDER_ACCEPTED, reason)

    def mark(self, mid: Decimal, equity: Decimal) -> MmReason:
        """Feed the guard the mid and the equity; trips the strategy scope on a kill."""
        if self.mm_guard is None:
            return MmReason.CHECK_ERROR
        try:
            self.mm_guard.set(mid=to_fixed(mid, ROUND_HALF_EVEN), equity=to_fixed(equity, ROUND_FLOOR))
        except Unrepresentable:
            self.mm_guard.set(halted=MmReason.CHECK_ERROR)
        self._sync_guard()
        reason = self.mm_guard.guard()
        self._guard_tripped(reason)
        return reason

    def _sync_guard(self) -> None:
        """Position and open quantities from execution reports: the venue's view is the truth."""
        if self.mm_guard is None:
            return
        open_buy = open_sell = Decimal(0)
        for o in self.live.values():
            if o.is_open:
                left = o.quantity - o.cum_qty
                if o.side is Side.BUY:
                    open_buy += left
                else:
                    open_sell += left
        try:
            position = to_fixed(self.net_position())
            self.mm_guard.set(position=position, open_buy=to_fixed(open_buy), open_sell=to_fixed(open_sell))
        except Unrepresentable:
            self.mm_guard.set(halted=MmReason.CHECK_ERROR)

    def _guard_tripped(self, reason: MmReason) -> None:
        if reason in (MmReason.KILL_INVENTORY, MmReason.KILL_DRAWDOWN, MmReason.CHECK_ERROR):
            if self.switch.blocking(self.context) is None:
                self.switch.trip(Scope.STRATEGY, self.strategy, f"MM_GUARD_{reason.name}", self.clock_ns())

    def cancel(self, cl_ord_id: str) -> bool:
        order = self.orders.get(cl_ord_id)
        if order is None or not order.is_open or self.session.state is not SessionState.ACTIVE:
            return False
        order.status = "PENDING_CANCEL"
        fields = [
            (Tag.ORIG_CL_ORD_ID, cl_ord_id),
            (Tag.CL_ORD_ID, self._id("F")),
            (Tag.SYMBOL, self.symbol),
            (Tag.SIDE, "1" if order.side is Side.BUY else "2"),
            (Tag.ORDER_QTY, format(order.quantity.normalize(), "f")),
            (Tag.TRANSACT_TIME, _fix_time(self.clock_ns())),
        ]
        self.session.send_app(MsgType.ORDER_CANCEL_REQUEST, fields)
        return True

    def cancel_open_entries(self, reason: str) -> int:
        sent = sum(
            self.cancel(o.cl_ord_id) for o in list(self.live.values()) if o.is_open and not o.reduces_exposure
        )
        if sent:
            self._emit("CANCEL_REQUESTED", reason=reason, orders=sent)
        return sent

    def net_position(self) -> Decimal:
        return self._net  # signed sum of every fill, kept as reports arrive

    def reducible(self, side: Side) -> Decimal:
        """Quantity a reduce-only order on ``side`` may still take without opening exposure.

        The position minus what working exits on the same side can still fill (FIA, "Best
        Practices for Automated Trading Risk Controls", 2024: reduce-only = never increase).
        """
        net = self._net
        if (side is Side.SELL and net <= 0) or (side is Side.BUY and net >= 0):
            return Decimal(0)
        pending = sum(
            (
                o.quantity - o.cum_qty
                for o in self.live.values()
                if o.is_open and o.reduces_exposure and o.side is side
            ),
            Decimal(0),
        )
        return max(abs(net) - pending, Decimal(0))

    # -- events --------------------------------------------------------------------------------
    def _emit(self, kind: str, **body: Any) -> None:
        if self.on_event is not None:
            self.on_event(kind, body)

    def _on_kill_switch(self, kind: str, body: dict[str, Any]) -> None:
        if kind == "KILL_SWITCH_TRIP" and self.switch.blocking(self.context) is not None:
            if self.session.state is SessionState.ACTIVE:
                self.cancel_open_entries("KILL_SWITCH")

    def _on_state(self, event: SessionEvent) -> None:
        self._emit("SESSION", state=str(event.state), reason=event.reason)
        if event.state is SessionState.DISCONNECTED and not event.reason.startswith("LOGOUT"):
            self.switch.trip(Scope.EXCHANGE, self.venue, f"FIX_SESSION_LOST: {event.reason}", self.clock_ns())

    def _on_app(self, msg: FixMessage) -> None:
        if msg.msg_type == MsgType.EXECUTION_REPORT:
            self._on_execution(msg)
        elif msg.msg_type == MsgType.ORDER_CANCEL_REJECT:
            order = self.orders.get(msg.require(Tag.ORIG_CL_ORD_ID))
            if order is not None and order.status == "PENDING_CANCEL":
                order.status = _STATUS.get(msg.get(Tag.ORD_STATUS) or "", "NEW")
                if not order.is_open:
                    self.live.pop(order.cl_ord_id, None)
            self._emit("CANCEL_REJECTED", cl_ord_id=msg.get(Tag.ORIG_CL_ORD_ID), text=msg.get(Tag.TEXT, ""))
        elif msg.msg_type == MsgType.REJECT:
            self._record_reject(f"session reject of seq {msg.get(Tag.REF_SEQ_NUM)}: {msg.get(Tag.TEXT, '')}")

    def _on_execution(self, msg: FixMessage) -> None:
        cl_ord_id = msg.get(Tag.ORIG_CL_ORD_ID) or msg.require(Tag.CL_ORD_ID)
        order = self.orders.get(cl_ord_id)
        if order is None:
            self._emit("UNKNOWN_EXECUTION", cl_ord_id=cl_ord_id)
            self.switch.trip(Scope.EXCHANGE, self.venue, f"UNKNOWN_ORDER {cl_ord_id}", self.clock_ns())
            return
        order.venue_order_id = msg.get(Tag.ORDER_ID)
        exec_type = msg.require(Tag.EXEC_TYPE)
        if exec_type in ("F", "1", "2"):  # trade
            qty, px = Decimal(msg.require(Tag.LAST_QTY)), Decimal(msg.require(Tag.LAST_PX))
            order.fills.append((qty, px))
            order.cum_qty += qty
            self._net += qty if order.side is Side.BUY else -qty
            order.avg_px = sum((q * p for q, p in order.fills), Decimal(0)) / order.cum_qty
            if order.cum_qty > order.quantity:
                self.switch.trip(Scope.EXCHANGE, self.venue, f"OVERFILL {cl_ord_id}", self.clock_ns())
        order.status = _STATUS.get(msg.require(Tag.ORD_STATUS), order.status)
        if not order.is_open:
            self.live.pop(cl_ord_id, None)
        order.text = msg.get(Tag.TEXT, "") or ""
        self._emit("EXECUTION", cl_ord_id=cl_ord_id, exec_type=exec_type, status=order.status)
        self._sync_guard()
        if order.status == "REJECTED":
            self._record_reject(f"order {cl_ord_id} rejected: {order.text}")

    def _record_reject(self, detail: str) -> None:
        self._emit("REJECTED", detail=detail)
        if self._rejects.record(self.clock_ns()):
            self.switch.trip(
                Scope.EXCHANGE, self.venue, f"{self._rejects.reason()} (last: {detail})", self.clock_ns()
            )
