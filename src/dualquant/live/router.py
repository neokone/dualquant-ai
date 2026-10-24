"""The LIVE order router: the only path from a decision to a venue (spec §0.3, §17.5, §17.6).

One router serves one account on one venue (one API key). Before anything is sent it checks, in
order, and refuses on the first failure (fail-closed):

1. the mode allows a submission and the adapter's environment is the mode's environment, so a
   simulation mode can never reach an adapter;
2. the account's authorization: active subscription, rights for this environment, explicit
   consent for production, instrument allowed;
3. the kill switch (platform, exchange, engine, tenant, account) for any order that adds exposure;
4. no order of the account in ``UNKNOWN_NEEDS_RECONCILIATION`` and a clean reconciliation recent
   enough, for any order that adds exposure (unknown account state means no new entry);
5. the risk engine, on an intent that must describe exactly what is sent;
6. the venue's instrument rules (tick, lot, minimum, maximum), checked locally.

The order is journaled before it is sent (write-ahead) and after every change. A timeout or a lost
response leaves the order ``UNKNOWN_NEEDS_RECONCILIATION``: it is queried by client id, never
re-sent. Each request carries a venue-side deadline, so an order the venue still does not know once
the deadline and a grace period have passed was never placed. ``reconcile`` compares open orders and
positions with the venue; any divergence trips the account's kill switch. The router never closes a
position by itself and never pretends that stopping the process closes one.
"""

from __future__ import annotations

import threading
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from dualquant.common.events import EngineId, Side
from dualquant.common.results import Outcome, Result
from dualquant.live.modes import Environment, ModeController, Recorder, may_submit
from dualquant.live.orders import ClientOrderIds, LiveOrder, OrderState, OrderStateError
from dualquant.live.venue import OrderRequest, OrderStatus, VenueAdapter, VenueError, VenueErrorKind
from dualquant.risk.kill_switch import KillSwitch, RejectWindow, Scope
from dualquant.risk.risk_engine import AccountState, OrderIntent, RiskEngine

_U = OrderState.UNKNOWN_NEEDS_RECONCILIATION


@dataclass(frozen=True, slots=True)
class AccountAuthorization:
    tenant_id: str
    account_id: str
    venue: str
    environments: frozenset[Environment]
    subscription_active: bool
    instruments: frozenset[str]
    production_consent_ns: int | None = None


@dataclass(frozen=True, slots=True)
class RouterSettings:
    trade_mode: str  # OKX tdMode for this account
    request_ttl_ns: int = 5_000_000_000  # venue discards a place request after this
    not_found_grace_ns: int = 10_000_000_000  # after the deadline, "not found" means never placed
    max_reconcile_age_ns: int = 60_000_000_000
    max_clock_skew_ns: int = 1_000_000_000


@dataclass(frozen=True, slots=True)
class LiveIntent:
    """A structured decision. ``risk`` is the risk engine's view of the same order, in base units."""

    engine_id: EngineId
    instrument_id: str
    side: Side
    size: Decimal  # venue units
    price: Decimal | None
    order_type: str
    reduce_only: bool
    reason: str
    risk: OrderIntent


@dataclass(slots=True)
class ReconcileReport:
    at_ns: int
    clean: bool
    divergences: list[str] = field(default_factory=list)
    resolved: list[str] = field(default_factory=list)
    clock_skew_ns: int | None = None


class LiveRouter:
    def __init__(
        self,
        *,
        authorization: AccountAuthorization,
        adapter: VenueAdapter,
        controller: ModeController,
        risk: RiskEngine,
        kill_switch: KillSwitch,
        journal: Recorder,
        settings: RouterSettings,
        rejects: RejectWindow,
        session_start_ns: int,
        history: Iterable[dict[str, Any]] = (),
    ) -> None:
        if adapter.venue != authorization.venue:
            raise ValueError(f"adapter venue {adapter.venue} != account venue {authorization.venue}")
        self.auth, self.adapter, self.controller = authorization, adapter, controller
        self.risk, self.kill_switch, self.journal = risk, kill_switch, journal
        self.settings, self.rejects = settings, rejects
        self._lock = threading.RLock()
        self.orders: dict[str, LiveOrder] = {}
        self.baseline: dict[str, Decimal] | None = None
        self.last_clean_reconcile_ns: int | None = None
        self.alerts: list[str] = []
        self._recover(history, session_start_ns)
        self._ids = ClientOrderIds(session_start_ns, used=set(self.orders))

    # recovery ----------------------------------------------------------------------------------

    def _recover(self, history: Iterable[dict[str, Any]], at_ns: int) -> None:
        """Rebuild orders and the position baseline from the journal of earlier sessions."""
        for rec in history:
            body = rec.get("body", {})
            if rec.get("kind") == "LIVE_ORDER" and body.get("account_id") == self.auth.account_id:
                self.orders[body["client_order_id"]] = LiveOrder.from_record(body)
            elif rec.get("kind") == "LIVE_BASELINE" and body.get("account_id") == self.auth.account_id:
                self.baseline = {k: Decimal(v) for k, v in body["positions"].items()}
        for order in self.orders.values():
            if order.state is OrderState.SUBMITTING:  # crashed between journal and answer
                self._advance(order, _U, at_ns, "RESTART: outcome of the send is unknown")

    def update_authorization(self, authorization: AccountAuthorization, at_ns: int) -> None:
        """Apply the platform's current view of this account (payment, revocation, consent).

        Takes effect for the next submission; the account, tenant and venue cannot change.
        """
        same = (authorization.tenant_id, authorization.account_id, authorization.venue)
        if same != (self.auth.tenant_id, self.auth.account_id, self.auth.venue):
            raise ValueError("an authorization update cannot move the router to another account")
        with self._lock:
            self.auth = authorization
            self.journal.append(
                "LIVE_AUTHORIZATION",
                {
                    "account_id": authorization.account_id,
                    "subscription_active": authorization.subscription_active,
                    "environments": sorted(e.value for e in authorization.environments),
                    "instruments": sorted(authorization.instruments),
                    "production_consent_ns": authorization.production_consent_ns,
                    "at_ns": at_ns,
                },
            )

    # helpers -----------------------------------------------------------------------------------

    def _context(self, engine_id: EngineId) -> list[tuple[Scope, str]]:
        return [
            (Scope.EXCHANGE, self.auth.venue),
            (Scope.ENGINE, engine_id.value),
            (Scope.TENANT, self.auth.tenant_id),
            (Scope.ACCOUNT, self.auth.account_id),
        ]

    def _refuse(self, code: str, detail: str) -> Result[LiveOrder]:
        return Result.failure(Outcome.ORDER_REFUSED, code, detail)

    def _alert(self, message: str, at_ns: int) -> None:
        self.alerts.append(message)
        self.journal.append(
            "LIVE_ALERT", {"account_id": self.auth.account_id, "message": message, "at_ns": at_ns}
        )

    def _advance(self, order: LiveOrder, to: OrderState, at_ns: int, reason: str, **kw: Any) -> None:
        try:
            order.advance(to, at_ns, reason, **kw)
        except OrderStateError as exc:
            self._alert(f"IMPOSSIBLE_TRANSITION {order.client_order_id}: {exc.message}", at_ns)
            self.kill_switch.trip(Scope.ACCOUNT, self.auth.account_id, f"ORDER_STATE: {exc.message}", at_ns)
            self.journal.append("LIVE_ORDER", order.record())
            raise
        self.journal.append("LIVE_ORDER", order.record())

    def _unresolved(self) -> list[str]:
        return [cid for cid, o in self.orders.items() if o.state in (_U, OrderState.SUBMITTING)]

    # submission --------------------------------------------------------------------------------

    def _precheck(self, intent: LiveIntent, account: AccountState, now_ns: int) -> Result[LiveOrder] | None:  # noqa: PLR0911, PLR0912 (ordered checklist)
        mode, env = self.controller.state()
        if not may_submit(mode, reduces_exposure=intent.reduce_only):
            return self._refuse("LIVE_MODE_FORBIDS", f"{mode} does not submit this order")
        if env is Environment.NONE or self.adapter.environment is not env:
            return self._refuse(
                "LIVE_ENVIRONMENT_MISMATCH", f"mode {mode}/{env}, adapter {self.adapter.environment}"
            )
        auth = self.auth
        if not auth.subscription_active and not intent.reduce_only:  # exits stay allowed (§17.2)
            return self._refuse("LIVE_SUBSCRIPTION_INACTIVE", auth.account_id)
        if env not in auth.environments:
            return self._refuse("LIVE_NO_RIGHTS", f"{auth.account_id} has no {env} rights")
        if env is Environment.PRODUCTION and auth.production_consent_ns is None:
            return self._refuse("LIVE_NO_CONSENT", f"{auth.account_id} has not consented to real trading")
        if intent.instrument_id not in auth.instruments:
            return self._refuse("LIVE_INSTRUMENT_NOT_ALLOWED", intent.instrument_id)
        if not intent.reduce_only:
            trip = self.kill_switch.blocking(self._context(intent.engine_id))
            if trip is not None:
                return self._refuse("LIVE_KILL_SWITCH", f"{trip.scope}:{trip.key} {trip.reason}")
            unresolved = self._unresolved()
            if unresolved:
                return self._refuse("LIVE_UNRESOLVED_ORDERS", ", ".join(sorted(unresolved)))
            last = self.last_clean_reconcile_ns
            if last is None or now_ns - last > self.settings.max_reconcile_age_ns:
                return self._refuse("LIVE_NOT_RECONCILED", "no recent clean reconciliation")
        if not intent.reason.strip():
            return self._refuse("LIVE_NO_REASON", "an order needs a recorded reason")
        rules = self.adapter.instrument_rules(intent.instrument_id)
        problem = rules.refusal(intent.size, intent.price)
        if problem is not None:
            return self._refuse("LIVE_INSTRUMENT_RULES", problem)
        if intent.price is not None and rules.passive_price(intent.price, intent.side) != intent.price:
            return self._refuse("LIVE_INSTRUMENT_RULES", f"price {intent.price} off tick")
        r = intent.risk
        mismatch = (
            r.engine_id is not intent.engine_id
            or r.instrument_id != intent.instrument_id
            or r.side is not intent.side
            or r.quantity != intent.size * rules.contract_value
            or r.reduces_exposure is not intent.reduce_only
            or (intent.price is not None and r.entry_price != intent.price)
        )
        if mismatch:
            return self._refuse(
                "LIVE_RISK_INTENT_MISMATCH", "the risk check does not describe the order sent"
            )
        if intent.order_type == "market" and not intent.reduce_only:
            return self._refuse("LIVE_MARKET_ENTRY", "entries must be priced (collar and planned loss)")
        verdict = self.risk.check(r, account, now_ns)
        if not verdict.ok:
            return self._refuse(str(verdict.reason_code), verdict.detail)
        return None

    def submit(self, intent: LiveIntent, account: AccountState, now_ns: int) -> Result[LiveOrder]:
        with self._lock:
            try:
                refused = self._precheck(intent, account, now_ns)
            except VenueError as exc:  # instrument rules could not be read: no submission
                return self._refuse("LIVE_VENUE_UNAVAILABLE", exc.message)
            if refused is not None:
                self.journal.append(
                    "LIVE_REFUSAL",
                    {
                        "account_id": self.auth.account_id,
                        "instrument_id": intent.instrument_id,
                        "code": str(refused.reason_code),
                        "detail": refused.detail,
                        "at_ns": now_ns,
                    },
                )
                return refused
            order = LiveOrder(
                client_order_id=self._ids.next(),
                tenant_id=self.auth.tenant_id,
                account_id=self.auth.account_id,
                venue=self.auth.venue,
                instrument_id=intent.instrument_id,
                side=intent.side,
                quantity=intent.size,
                price=intent.price,
                order_type=intent.order_type,
                reduce_only=intent.reduce_only,
                created_ns=now_ns,
                intent_reason=intent.reason,
            )
            self.orders[order.client_order_id] = order
            self._advance(order, OrderState.RISK_APPROVED, now_ns, "pre-trade checks passed")
            order.sent_ns = now_ns
            # write-ahead: SUBMITTING is on disk before the request leaves the process
            self._advance(order, OrderState.SUBMITTING, now_ns, "sending")
            request = OrderRequest(
                order.client_order_id,
                order.instrument_id,
                order.side,
                order.quantity,
                order.price,
                order.order_type,
                order.reduce_only,
                self.settings.trade_mode,
                now_ns + self.settings.request_ttl_ns,
            )
            try:
                ack = self.adapter.place(request)
            except VenueError as exc:
                return self._send_failed(order, exc, now_ns)
            except Exception as exc:  # a defect after the send started: the outcome is unknown
                self._advance(order, _U, now_ns, f"SEND_DEFECT {type(exc).__name__}: {exc}")
                return self._refuse("LIVE_ORDER_UNKNOWN", order.client_order_id)
            self._advance(
                order,
                OrderState.ACKNOWLEDGED,
                ack.at_ns,
                "venue acknowledged",
                venue_order_id=ack.venue_order_id,
            )
            return Result.success(Outcome.ORDER_ACCEPTED, order)

    def _send_failed(self, order: LiveOrder, exc: VenueError, now_ns: int) -> Result[LiveOrder]:
        if exc.kind is VenueErrorKind.UNKNOWN_OUTCOME:
            self._advance(order, _U, now_ns, f"{exc.venue_code}: outcome unknown, query before anything else")
            return self._refuse("LIVE_ORDER_UNKNOWN", order.client_order_id)
        if exc.kind not in (VenueErrorKind.REJECTED, VenueErrorKind.RATE_LIMITED, VenueErrorKind.AUTH):
            # NOT_FOUND / TRANSIENT are read outcomes; on a send they prove nothing
            self._advance(order, _U, now_ns, f"{exc.kind}:{exc.venue_code} on a send")
            return self._refuse("LIVE_ORDER_UNKNOWN", order.client_order_id)
        self._advance(order, OrderState.REJECTED, now_ns, f"{exc.kind}:{exc.venue_code} {exc.message}")
        if exc.kind is VenueErrorKind.AUTH:
            self.kill_switch.trip(Scope.ACCOUNT, self.auth.account_id, f"VENUE_AUTH: {exc.message}", now_ns)
            self.controller.emergency_stop(f"venue authentication failed: {exc.venue_code}", now_ns)
        elif self.rejects.record(now_ns):
            self.kill_switch.trip(Scope.ACCOUNT, self.auth.account_id, self.rejects.reason(), now_ns)
        return self._refuse("LIVE_VENUE_REJECTED", f"{exc.venue_code}: {exc.message}")

    # order updates -----------------------------------------------------------------------------

    def _apply_status(self, order: LiveOrder, st: OrderStatus, now_ns: int) -> None:
        if st.size != order.quantity or st.instrument_id != order.instrument_id:
            self._alert(f"VENUE_ORDER_MISMATCH {order.client_order_id}: {st}", now_ns)
            self.kill_switch.trip(Scope.ACCOUNT, self.auth.account_id, "VENUE_ORDER_MISMATCH", now_ns)
            return
        target = st.state
        if target is OrderState.CANCELED and order.state is OrderState.CANCELED:
            return
        same_state = target is order.state and st.filled_size == order.filled_qty
        if same_state and (st.venue_order_id == order.venue_order_id or not st.venue_order_id):
            return
        if target is OrderState.ACKNOWLEDGED and st.filled_size > 0:
            target = OrderState.PARTIALLY_FILLED
        self._advance(
            order,
            target,
            st.updated_ns or now_ns,
            f"venue state {st.venue_state}",
            venue_order_id=st.venue_order_id or None,
            filled_qty=st.filled_size,
            avg_price=st.avg_price,
            fee=st.fee,
        )

    def refresh(self, client_order_id: str, now_ns: int) -> LiveOrder:
        """Query the venue for one order and apply what it reports."""
        with self._lock:
            order = self.orders[client_order_id]
            if order.terminal:
                return order
            try:
                st = self.adapter.get_order(order.instrument_id, client_order_id)
            except VenueError as exc:
                if exc.kind is not VenueErrorKind.NOT_FOUND:
                    raise
                self._not_found(order, now_ns)
                return order
            self._apply_status(order, st, now_ns)
            return order

    def _not_found(self, order: LiveOrder, now_ns: int) -> None:
        if order.state in (_U, OrderState.SUBMITTING):
            sent = order.sent_ns if order.sent_ns is not None else order.created_ns
            deadline = sent + self.settings.request_ttl_ns + self.settings.not_found_grace_ns
            if now_ns > deadline:
                if order.state is OrderState.SUBMITTING:
                    self._advance(order, _U, now_ns, "not found while submitting")
                self._advance(order, OrderState.REJECTED, now_ns, "NOT_FOUND_AFTER_DEADLINE: never placed")
            return  # before the deadline the request may still be in flight: stay unknown
        self._alert(f"ORDER_VANISHED {order.client_order_id} was {order.state}", now_ns)
        self.kill_switch.trip(Scope.ACCOUNT, self.auth.account_id, "ORDER_VANISHED", now_ns)

    def cancel(self, client_order_id: str, now_ns: int) -> Result[LiveOrder]:
        """Ask the venue to cancel; the state changes only when the venue reports it."""
        with self._lock:
            order = self.orders.get(client_order_id)
            if order is None or order.terminal:
                return self._refuse("LIVE_CANCEL_NOTHING", client_order_id)
            env = self.controller.environment
            if env is Environment.NONE or self.adapter.environment is not env:
                return self._refuse("LIVE_ENVIRONMENT_MISMATCH", f"{env} vs {self.adapter.environment}")
            try:
                self.adapter.cancel(order.instrument_id, client_order_id)
            except VenueError as exc:
                if exc.kind in (VenueErrorKind.AUTH, VenueErrorKind.RATE_LIMITED):
                    return self._refuse("LIVE_CANCEL_FAILED", f"{exc.venue_code}: {exc.message}")
                # refused (already filled or canceled) or unknown: the order state says which
            try:
                self.refresh(client_order_id, now_ns)
            except VenueError as exc:
                return self._refuse("LIVE_CANCEL_UNCONFIRMED", f"{exc.venue_code}: {exc.message}")
            return Result.success(Outcome.PROCESSED, order)

    # reconciliation ----------------------------------------------------------------------------

    def expected_positions(self) -> dict[str, Decimal]:
        out = dict(self.baseline or {})
        for o in self.orders.values():
            if o.filled_qty:
                signed = o.filled_qty if o.side is Side.BUY else -o.filled_qty
                out[o.instrument_id] = out.get(o.instrument_id, Decimal(0)) + signed
        return {k: v for k, v in out.items() if v != 0}

    def reconcile(self, now_ns: int) -> ReconcileReport:  # noqa: PLR0912 (one branch per divergence class)
        """Venue = source of truth for orders and positions; any divergence trips the account."""
        with self._lock:
            report = ReconcileReport(now_ns, clean=False)
            try:
                server_ns = self.adapter.server_time_ns()
                report.clock_skew_ns = server_ns - now_ns
                if abs(report.clock_skew_ns) > self.settings.max_clock_skew_ns:
                    report.divergences.append(f"CLOCK_SKEW {report.clock_skew_ns / 1e6:.0f} ms")
                venue_open = {o.client_order_id: o for o in self.adapter.open_orders()}
                for cid, st in venue_open.items():
                    local = self.orders.get(cid)
                    if local is None:
                        report.divergences.append(f"UNKNOWN_VENUE_ORDER {cid or st.venue_order_id}")
                    else:
                        self._apply_status(local, st, now_ns)
                for cid, order in list(self.orders.items()):
                    if order.terminal or cid in venue_open:
                        continue
                    before = order.state
                    self.refresh(cid, now_ns)
                    if order.terminal:
                        report.resolved.append(f"{cid} {before}->{order.state}")
                    elif order.state is _U:
                        report.divergences.append(f"UNRESOLVED {cid}")
                    else:
                        report.divergences.append(f"NOT_OPEN_AT_VENUE {cid} {order.state}")
                venue_pos = {p.instrument_id: p.size for p in self.adapter.positions()}
            except VenueError as exc:
                report.divergences.append(f"VENUE_UNREADABLE {exc.kind}:{exc.venue_code} {exc.message}")
                venue_pos = None
            except OrderStateError as exc:
                report.divergences.append(f"IMPOSSIBLE_TRANSITION {exc.message}")
                venue_pos = None
            if venue_pos is not None:
                if self.baseline is None:
                    # first contact: what the venue holds before any order of ours is the baseline
                    fills = any(o.filled_qty for o in self.orders.values())
                    if fills:
                        report.divergences.append("NO_BASELINE with recorded fills")
                    else:
                        self.baseline = dict(venue_pos)
                        self.journal.append(
                            "LIVE_BASELINE",
                            {
                                "account_id": self.auth.account_id,
                                "positions": {k: str(v) for k, v in venue_pos.items()},
                                "at_ns": now_ns,
                            },
                        )
                expected = self.expected_positions()
                for inst in sorted(set(expected) | set(venue_pos)):
                    want, have = expected.get(inst, Decimal(0)), venue_pos.get(inst, Decimal(0))
                    if want != have:
                        report.divergences.append(f"POSITION {inst} expected {want} venue {have}")
            report.clean = not report.divergences
            if report.clean:
                self.last_clean_reconcile_ns = now_ns
            else:
                self.kill_switch.trip(
                    Scope.ACCOUNT,
                    self.auth.account_id,
                    "RECONCILIATION: " + "; ".join(report.divergences),
                    now_ns,
                )
            self.journal.append(
                "LIVE_RECONCILE",
                {
                    "account_id": self.auth.account_id,
                    "at_ns": now_ns,
                    "clean": report.clean,
                    "divergences": report.divergences,
                    "resolved": report.resolved,
                    "clock_skew_ns": report.clock_skew_ns,
                    "mode": self.controller.mode.value,
                },
            )
            return report

    @property
    def venue_flat(self) -> bool:
        """True when none of our orders is open and our fills net to zero (for leaving a venue)."""
        with self._lock:
            if not all(o.terminal for o in self.orders.values()):
                return False
            base = self.baseline or {}
            own = self.expected_positions()
            return all(own.get(k, Decimal(0)) == base.get(k, Decimal(0)) for k in set(own) | set(base))
