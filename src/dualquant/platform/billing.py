"""Subscriptions, payment events and rights (spec §17.2, deliverables 22-24).

The backend is the only authority on rights. A subscription becomes ACTIVE only when a payment is
confirmed by a provider webhook whose signature, timestamp, amount and currency all check out; a
browser coming back from a checkout page changes nothing. Webhooks are processed idempotently (the
provider event id is the primary key) and out-of-order events older than the last applied one are
recorded but not applied. Every status change is written to ``subscription_history`` with its
reason and the plan version in force, and to the audit trail.

When rights are lost the policy is ``REDUCE_ONLY``: no new LIVE exposure, protective exits and
reductions continue, nothing is liquidated blindly (see :mod:`dualquant.platform.access`).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from dualquant.common.errors import BillingError, SecurityError
from dualquant.platform.db import PlatformDB
from dualquant.platform.identity import IdentityService, Permission, Principal
from dualquant.platform.plans import BillingPolicy, CatalogStore

DAY_NS = 86_400 * 10**9
PENDING_PAYMENT_DAYS = 7


class SubStatus(StrEnum):
    PENDING_PAYMENT = "PENDING_PAYMENT"  # created, no confirmed payment yet: no rights
    TRIAL = "TRIAL"
    ACTIVE = "ACTIVE"
    PAST_DUE = "PAST_DUE"
    GRACE_PERIOD = "GRACE_PERIOD"
    CANCELED = "CANCELED"  # canceled at period end: rights until then
    EXPIRED = "EXPIRED"
    REFUNDED = "REFUNDED"
    DISPUTED = "DISPUTED"
    SUSPENDED = "SUSPENDED"


S = SubStatus
ALLOWED: dict[SubStatus, frozenset[SubStatus]] = {
    S.PENDING_PAYMENT: frozenset({S.ACTIVE, S.EXPIRED}),
    S.TRIAL: frozenset({S.ACTIVE, S.CANCELED, S.EXPIRED, S.SUSPENDED}),
    S.ACTIVE: frozenset({S.ACTIVE, S.PAST_DUE, S.CANCELED, S.REFUNDED, S.DISPUTED, S.SUSPENDED, S.EXPIRED}),
    S.PAST_DUE: frozenset(
        {S.ACTIVE, S.GRACE_PERIOD, S.CANCELED, S.REFUNDED, S.DISPUTED, S.SUSPENDED, S.EXPIRED}
    ),
    S.GRACE_PERIOD: frozenset({S.ACTIVE, S.CANCELED, S.REFUNDED, S.DISPUTED, S.SUSPENDED, S.EXPIRED}),
    S.CANCELED: frozenset({S.ACTIVE, S.REFUNDED, S.DISPUTED, S.SUSPENDED, S.EXPIRED}),
    S.EXPIRED: frozenset({S.ACTIVE}),
    S.REFUNDED: frozenset({S.ACTIVE, S.EXPIRED}),
    S.DISPUTED: frozenset({S.ACTIVE, S.REFUNDED, S.SUSPENDED, S.EXPIRED}),
    S.SUSPENDED: frozenset({S.ACTIVE, S.EXPIRED}),
}


@dataclass(frozen=True, slots=True)
class Rights:
    status: SubStatus
    active: bool  # the service may be used (dashboard, paper, shadow)
    live_new_exposure: bool  # new LIVE positions may be opened
    warning: str | None
    plan_id: str | None
    catalog_version: int | None


def rights_of(row: Any, policy: BillingPolicy, now_ns: int) -> Rights:
    """Rights for one subscription row at ``now_ns`` (a pure function of the stored state)."""
    if row is None:
        return Rights(S.EXPIRED, False, False, "no subscription", None, None)
    st = SubStatus(row["status"])
    end = row["period_end_ns"]
    in_period = end is not None and now_ns < int(end)
    plan, ver = str(row["plan_id"]), int(row["catalog_version"])
    if st is S.ACTIVE:
        return Rights(st, True, True, None, plan, ver)
    if st is S.TRIAL:
        return Rights(st, in_period, in_period and policy.trial_allows_live, None, plan, ver)
    if st is S.CANCELED:
        return Rights(st, in_period, in_period, "canceled: rights end with the paid period", plan, ver)
    if st in (S.PAST_DUE, S.GRACE_PERIOD):
        warn = (
            "payment late: new LIVE positions are blocked"
            if not policy.grace_allows_new_live
            else "payment late"
        )
        return Rights(st, True, policy.grace_allows_new_live, warn, plan, ver)
    return Rights(st, False, False, f"subscription {st}", plan, ver)


class EventType(StrEnum):
    LINK = "LINK"  # provider subscription created for our subscription (no rights by itself)
    PAYMENT_CONFIRMED = "PAYMENT_CONFIRMED"
    PAYMENT_FAILED = "PAYMENT_FAILED"
    REFUNDED = "REFUNDED"
    DISPUTE_OPENED = "DISPUTE_OPENED"
    DISPUTE_WON = "DISPUTE_WON"
    DISPUTE_LOST = "DISPUTE_LOST"
    CANCEL_AT_PERIOD_END = "CANCEL_AT_PERIOD_END"
    PROVIDER_ENDED = "PROVIDER_ENDED"
    IGNORED = "IGNORED"  # an event type we do not act on


@dataclass(frozen=True, slots=True)
class PaymentEvent:
    """A provider event after signature verification and parsing (no card data, ever)."""

    provider: str
    event_id: str
    type: EventType
    created_ns: int
    provider_subscription_id: str | None = None
    our_subscription_id: str | None = None  # only on LINK, from our own checkout reference
    customer_id: str | None = None
    invoice_id: str | None = None
    amount_minor: int | None = None
    currency: str | None = None
    period_start_ns: int | None = None
    period_end_ns: int | None = None
    full_refund: bool = True


# Stripe-format webhooks ----------------------------------------------------------------------


def verify_stripe_signature(
    payload: bytes, header: str, secrets_: list[str], *, now_s: int, tolerance_s: int
) -> None:
    """``Stripe-Signature: t=<unix>,v1=<hex>[,v1=...]`` over ``"<t>.<payload>"`` (HMAC-SHA256).

    Several endpoint secrets may be valid during a rotation; any one matching is enough.
    """
    parts: dict[str, list[str]] = {}
    for item in header.split(","):
        key, _, value = item.strip().partition("=")
        parts.setdefault(key, []).append(value)
    try:
        ts = int(parts["t"][0])
    except (KeyError, ValueError) as exc:
        raise SecurityError("WEBHOOK_SIGNATURE", "no timestamp in the signature header") from exc
    if abs(now_s - ts) > tolerance_s:
        raise SecurityError("WEBHOOK_STALE", "signed timestamp outside the tolerance window")
    signed = str(ts).encode() + b"." + payload
    candidates = parts.get("v1", [])
    for secret in secrets_:
        expected = hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest()
        if any(hmac.compare_digest(expected, c) for c in candidates):
            return
    raise SecurityError("WEBHOOK_SIGNATURE", "signature does not match")


def _period(obj: dict[str, Any]) -> tuple[int | None, int | None]:
    lines = ((obj.get("lines") or {}).get("data")) or []
    if lines and isinstance(lines[0], dict) and isinstance(lines[0].get("period"), dict):
        p = lines[0]["period"]
        return int(p["start"]) * 10**9, int(p["end"]) * 10**9
    return None, None


def parse_stripe_event(doc: dict[str, Any]) -> PaymentEvent:  # noqa: PLR0911 (one return per type)
    """Map the Stripe event types this platform acts on; anything else becomes IGNORED."""
    try:
        event_id, kind, created = str(doc["id"]), str(doc["type"]), int(doc["created"]) * 10**9
        obj = doc["data"]["object"]
    except (KeyError, TypeError, ValueError) as exc:
        raise SecurityError("WEBHOOK_MALFORMED", "event does not have id, type, created and object") from exc
    if not isinstance(obj, dict):
        raise SecurityError("WEBHOOK_MALFORMED", "event object is not an object")
    base: dict[str, Any] = {"provider": "stripe", "event_id": event_id, "created_ns": created}
    sub = obj.get("subscription")
    if kind == "checkout.session.completed":
        return PaymentEvent(
            type=EventType.LINK,
            provider_subscription_id=sub,
            our_subscription_id=obj.get("client_reference_id"),
            customer_id=obj.get("customer"),
            **base,
        )
    if kind in ("invoice.paid", "invoice.payment_failed"):
        start, end = _period(obj)
        paid = kind == "invoice.paid"
        return PaymentEvent(
            type=EventType.PAYMENT_CONFIRMED if paid else EventType.PAYMENT_FAILED,
            provider_subscription_id=sub,
            customer_id=obj.get("customer"),
            invoice_id=obj.get("id"),
            amount_minor=obj.get("amount_paid" if paid else "amount_due"),
            currency=str(obj.get("currency", "")).upper() or None,
            period_start_ns=start,
            period_end_ns=end,
            **base,
        )
    if kind == "charge.refunded":
        amount, refunded = obj.get("amount"), obj.get("amount_refunded")
        return PaymentEvent(
            type=EventType.REFUNDED,
            invoice_id=obj.get("invoice"),
            amount_minor=refunded,
            currency=str(obj.get("currency", "")).upper() or None,
            full_refund=amount == refunded,
            **base,
        )
    if kind in ("charge.dispute.created", "charge.dispute.closed"):
        if kind == "charge.dispute.created":
            t = EventType.DISPUTE_OPENED
        else:
            t = EventType.DISPUTE_WON if obj.get("status") == "won" else EventType.DISPUTE_LOST
        invoice = (obj.get("evidence_details") or {}).get("invoice") or obj.get("invoice")
        return PaymentEvent(type=t, invoice_id=invoice, **base)
    if kind == "customer.subscription.updated" and obj.get("cancel_at_period_end") is True:
        return PaymentEvent(
            type=EventType.CANCEL_AT_PERIOD_END, provider_subscription_id=obj.get("id"), **base
        )
    if kind == "customer.subscription.deleted":
        return PaymentEvent(type=EventType.PROVIDER_ENDED, provider_subscription_id=obj.get("id"), **base)
    return PaymentEvent(type=EventType.IGNORED, **base)


# the service ---------------------------------------------------------------------------------


class BillingService:
    def __init__(
        self,
        db: PlatformDB,
        catalogs: CatalogStore,
        policy: BillingPolicy,
        identity: IdentityService,
        *,
        clock_ns: Callable[[], int] = time.time_ns,
    ) -> None:
        self.db, self.catalogs, self.policy, self.identity = db, catalogs, policy, identity
        self._clock_ns = clock_ns

    # reads -------------------------------------------------------------------------------------

    def current(self, tenant_id: str) -> Any:
        """The tenant's most recent subscription row (one live subscription per tenant)."""
        return self.db.one(
            "SELECT * FROM subscriptions WHERE tenant_id = ? ORDER BY created_ns DESC LIMIT 1", (tenant_id,)
        )

    def rights(self, tenant_id: str, now_ns: int | None = None) -> Rights:
        return rights_of(self.current(tenant_id), self.policy, self._clock_ns() if now_ns is None else now_ns)

    def history(self, principal: Principal, tenant_id: str) -> list[dict[str, Any]]:
        perm = Permission.VIEW_OWN if tenant_id == principal.tenant_id else Permission.VIEW_TENANT_STATUS
        self.identity.authorize(principal, perm, tenant_id, action="SUBSCRIPTION_HISTORY")
        rows = self.db.query(
            "SELECT from_status, to_status, plan_id, catalog_version, at_ns, reason FROM subscription_history"
            " WHERE tenant_id = ? ORDER BY id",
            (tenant_id,),
        )
        return [dict(r) for r in rows]

    # transitions -------------------------------------------------------------------------------

    def _move(
        self,
        c: Any,
        row: Any,
        to: SubStatus,
        at_ns: int,
        reason: str,
        *,
        event_id: str | None = None,
        actor: str = "billing",
        **fields: Any,
    ) -> None:
        frm = SubStatus(row["status"])
        if to not in ALLOWED[frm]:
            raise BillingError("SUBSCRIPTION_TRANSITION", f"{frm} -> {to} is not allowed")
        sets = ", ".join(f"{k} = ?" for k in ("status", "updated_ns", *fields))
        c.execute(
            f"UPDATE subscriptions SET {sets} WHERE subscription_id = ?",  # noqa: S608 (fixed column names)
            (to, at_ns, *fields.values(), row["subscription_id"]),
        )
        c.execute(
            "INSERT INTO subscription_history (subscription_id, tenant_id, from_status, to_status, plan_id,"
            " catalog_version, at_ns, reason, event_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                row["subscription_id"],
                row["tenant_id"],
                frm,
                to,
                row["plan_id"],
                row["catalog_version"],
                at_ns,
                reason,
                event_id,
            ),
        )
        self.db.audit(
            c,
            at_ns=at_ns,
            actor=actor,
            tenant_id=row["tenant_id"],
            action="SUBSCRIPTION_STATUS",
            target=row["subscription_id"],
            detail={"from": frm, "to": to, "reason": reason, "event_id": event_id},
        )

    def start(self, principal: Principal, plan_id: str, *, trial: bool = False) -> str:
        """Create the tenant's subscription: TRIAL (if allowed) or PENDING_PAYMENT. No rights are paid."""
        self.identity.authorize(
            principal, Permission.MANAGE_OWN_SUBSCRIPTION, principal.tenant_id, action="SUBSCRIBE"
        )
        catalog = self.catalogs.latest()
        plan = catalog.plan(plan_id)
        if not plan.sellable:
            raise BillingError(
                "PLAN_NOT_SELLABLE", f"{plan_id}: price or capital band not validated by the owner"
            )
        now = self._clock_ns()
        cur = self.current(principal.tenant_id)
        if cur is not None and rights_of(cur, self.policy, now).active:
            raise BillingError("SUBSCRIPTION_EXISTS", "the tenant already has a subscription with rights")
        if trial and self.policy.trial_days == 0:
            raise BillingError("TRIAL_DISABLED", "the policy offers no trial")
        if trial and self.db.one(
            "SELECT 1 FROM subscription_history WHERE tenant_id = ? AND to_status = 'TRIAL'",
            (principal.tenant_id,),
        ):
            raise BillingError("TRIAL_USED", "one trial per tenant")
        sid = f"sub_{secrets.token_hex(10)}"
        status = S.TRIAL if trial else S.PENDING_PAYMENT
        end = now + self.policy.trial_days * DAY_NS if trial else None
        with self.db.tx() as c:
            c.execute(
                "INSERT INTO subscriptions (subscription_id, tenant_id, plan_id, catalog_version, status,"
                " period_start_ns, period_end_ns, created_ns, updated_ns) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    sid,
                    principal.tenant_id,
                    plan_id,
                    catalog.version,
                    status,
                    now if trial else None,
                    end,
                    now,
                    now,
                ),
            )
            c.execute(
                "INSERT INTO subscription_history (subscription_id, tenant_id, from_status, to_status,"
                " plan_id,"
                " catalog_version, at_ns, reason) VALUES (?, ?, NULL, ?, ?, ?, ?, ?)",
                (
                    sid,
                    principal.tenant_id,
                    status,
                    plan_id,
                    catalog.version,
                    now,
                    "created by the subscriber",
                ),
            )
            self.db.audit(
                c,
                at_ns=now,
                actor=principal.actor,
                tenant_id=principal.tenant_id,
                action="SUBSCRIPTION_CREATED",
                target=sid,
                detail={"plan": plan_id, "status": status},
            )
        return sid

    def browser_return(self, principal: Principal, subscription_id: str) -> Rights:
        """The checkout page sent the browser back. This confirms nothing; it only reports state."""
        self.identity.authorize(principal, Permission.VIEW_OWN, principal.tenant_id, action="CHECKOUT_RETURN")
        row = self.db.one(
            "SELECT * FROM subscriptions WHERE subscription_id = ? AND tenant_id = ?",
            (subscription_id, principal.tenant_id),
        )
        return rights_of(row, self.policy, self._clock_ns())

    def advance(self, now_ns: int | None = None) -> int:
        """Apply time-driven transitions (period ends, grace). Returns how many changed."""
        now = self._clock_ns() if now_ns is None else now_ns
        p = self.policy
        moved = 0
        for row in self.db.query(
            "SELECT * FROM subscriptions WHERE status IN"
            " ('PENDING_PAYMENT','TRIAL','ACTIVE','PAST_DUE','GRACE_PERIOD','CANCELED')"
        ):
            st, end = SubStatus(row["status"]), row["period_end_ns"]
            with self.db.tx() as c:
                if st is S.PENDING_PAYMENT and now - int(row["created_ns"]) > PENDING_PAYMENT_DAYS * DAY_NS:
                    self._move(c, row, S.EXPIRED, now, "no confirmed payment")
                elif st in (S.TRIAL, S.CANCELED) and end is not None and now >= int(end):
                    self._move(c, row, S.EXPIRED, now, "period ended")
                elif (
                    st is S.ACTIVE
                    and end is not None
                    and now >= int(end) + p.renewal_slack_hours * 3600 * 10**9
                ):
                    self._move(c, row, S.PAST_DUE, now, "no renewal confirmed", past_due_since_ns=now)
                elif (
                    st is S.PAST_DUE
                    and now - int(row["past_due_since_ns"] or now) >= p.past_due_days * DAY_NS
                ):
                    self._move(
                        c,
                        row,
                        S.GRACE_PERIOD,
                        now,
                        "payment still missing: grace period",
                        grace_until_ns=now + p.grace_days * DAY_NS,
                    )
                elif st is S.GRACE_PERIOD and now >= int(row["grace_until_ns"] or now):
                    self._move(c, row, S.EXPIRED, now, "grace period ended")
                else:
                    continue
            moved += 1
        return moved

    def suspend(self, principal: Principal, tenant_id: str, reason: str) -> None:
        self.identity.authorize(
            principal, Permission.BILLING_MANAGE, tenant_id, action="SUBSCRIPTION_SUSPEND"
        )
        row = self.current(tenant_id)
        if row is None:
            raise BillingError("SUBSCRIPTION_MISSING", tenant_id)
        with self.db.tx() as c:
            self._move(c, row, S.SUSPENDED, self._clock_ns(), reason, actor=principal.actor)

    def reinstate(self, principal: Principal, tenant_id: str, reason: str) -> None:
        """Lift a suspension. Rights return only if the paid period has not ended."""
        self.identity.authorize(
            principal, Permission.BILLING_MANAGE, tenant_id, action="SUBSCRIPTION_REINSTATE"
        )
        row = self.current(tenant_id)
        if row is None or row["status"] != S.SUSPENDED:
            raise BillingError("SUBSCRIPTION_NOT_SUSPENDED", tenant_id)
        now = self._clock_ns()
        to = S.ACTIVE if row["period_end_ns"] is not None and now < int(row["period_end_ns"]) else S.EXPIRED
        with self.db.tx() as c:
            self._move(c, row, to, now, reason, actor=principal.actor)

    # webhooks ----------------------------------------------------------------------------------

    def handle_stripe_webhook(
        self, payload: bytes, signature_header: str, endpoint_secrets: list[str]
    ) -> str:
        """Verify, parse and apply one webhook delivery. Returns the recorded outcome."""
        now = self._clock_ns()
        verify_stripe_signature(
            payload,
            signature_header,
            endpoint_secrets,
            now_s=now // 10**9,
            tolerance_s=self.policy.webhook_tolerance_s,
        )
        try:
            doc = json.loads(payload)
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise SecurityError("WEBHOOK_MALFORMED", "body is not JSON") from exc
        if not isinstance(doc, dict):
            raise SecurityError("WEBHOOK_MALFORMED", "body is not an object")
        return self.apply(parse_stripe_event(doc), received_ns=now)

    def _record(  # noqa: PLR0917 (internal helper with one call shape)
        self,
        c: Any,
        ev: PaymentEvent,
        received_ns: int,
        outcome: str,
        detail: str,
        tenant_id: str | None,
        subscription_id: str | None,
    ) -> str:
        c.execute(
            "INSERT INTO payment_events VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                ev.event_id,
                ev.provider,
                ev.type,
                ev.created_ns,
                received_ns,
                tenant_id,
                subscription_id,
                outcome,
                detail,
            ),
        )
        self.db.audit(
            c,
            at_ns=received_ns,
            actor=f"provider:{ev.provider}",
            tenant_id=tenant_id,
            action="PAYMENT_EVENT",
            target=ev.event_id,
            detail={"type": ev.type, "outcome": outcome},
        )
        return outcome

    def _subscription_for(self, c: Any, ev: PaymentEvent) -> Any:
        if ev.type is EventType.LINK:
            return c.execute(
                "SELECT * FROM subscriptions WHERE subscription_id = ?", (ev.our_subscription_id,)
            ).fetchone()
        if ev.provider_subscription_id:
            return c.execute(
                "SELECT * FROM subscriptions WHERE provider = ? AND provider_subscription_id = ?",
                (ev.provider, ev.provider_subscription_id),
            ).fetchone()
        if ev.invoice_id:
            inv = c.execute(
                "SELECT subscription_id FROM invoices WHERE invoice_id = ? AND provider = ?",
                (ev.invoice_id, ev.provider),
            ).fetchone()
            if inv is not None:
                return c.execute(
                    "SELECT * FROM subscriptions WHERE subscription_id = ?", (inv["subscription_id"],)
                ).fetchone()
        return None

    def apply(self, ev: PaymentEvent, *, received_ns: int) -> str:  # noqa: PLR0911, PLR0912 (one branch per event type)
        with self.db.tx() as c:
            if c.execute("SELECT 1 FROM payment_events WHERE event_id = ?", (ev.event_id,)).fetchone():
                return "DUPLICATE"  # delivered again: already handled, nothing changes
            if ev.type is EventType.IGNORED:
                return self._record(c, ev, received_ns, "IGNORED", "type not acted on", None, None)
            row = self._subscription_for(c, ev)
            if row is None:
                return self._record(
                    c, ev, received_ns, "UNMATCHED", "no subscription for this event", None, None
                )
            tid, sid = row["tenant_id"], row["subscription_id"]
            if ev.type is EventType.LINK:
                if row["provider_subscription_id"] not in (None, ev.provider_subscription_id):
                    return self._record(
                        c, ev, received_ns, "REJECTED", "subscription already linked elsewhere", tid, sid
                    )
                c.execute(
                    "UPDATE subscriptions SET provider = ?, provider_subscription_id = ?,"
                    " provider_customer_id = ?"
                    " WHERE subscription_id = ?",
                    (ev.provider, ev.provider_subscription_id, ev.customer_id, sid),
                )
                return self._record(
                    c, ev, received_ns, "APPLIED", "linked; rights wait for a paid invoice", tid, sid
                )
            if ev.created_ns < int(row["last_provider_event_ns"]):
                return self._record(
                    c, ev, received_ns, "STALE", "older than the last applied event", tid, sid
                )
            st = SubStatus(row["status"])
            reason = f"{ev.provider} {ev.type}"
            if ev.type is EventType.PAYMENT_CONFIRMED:
                catalog = self.catalogs.get(int(row["catalog_version"]))
                plan = catalog.plan(row["plan_id"])
                if ev.amount_minor != plan.price.amount_minor or ev.currency != catalog.currency:
                    return self._record(
                        c,
                        ev,
                        received_ns,
                        "REJECTED",
                        f"paid {ev.amount_minor} {ev.currency}, plan costs {plan.price.amount_minor}"
                        f" {catalog.currency}",
                        tid,
                        sid,
                    )
                if ev.period_end_ns is None or ev.period_end_ns <= received_ns - DAY_NS:
                    return self._record(
                        c, ev, received_ns, "REJECTED", "invoice period missing or already over", tid, sid
                    )
                c.execute(
                    "INSERT INTO invoices VALUES (?, ?, ?, ?, ?, ?, 'PAID', ?, ?, ?) ON"
                    " CONFLICT(invoice_id) DO UPDATE"
                    " SET status = 'PAID', updated_ns = excluded.updated_ns",
                    (
                        ev.invoice_id,
                        ev.provider,
                        tid,
                        sid,
                        ev.amount_minor,
                        ev.currency,
                        ev.period_start_ns,
                        ev.period_end_ns,
                        received_ns,
                    ),
                )
                if st not in (S.SUSPENDED, S.DISPUTED):  # those need a person or the dispute outcome
                    self._move(
                        c,
                        row,
                        S.ACTIVE,
                        received_ns,
                        reason,
                        event_id=ev.event_id,
                        period_start_ns=ev.period_start_ns,
                        period_end_ns=ev.period_end_ns,
                        past_due_since_ns=None,
                        grace_until_ns=None,
                        last_provider_event_ns=ev.created_ns,
                    )
                    return self._record(c, ev, received_ns, "APPLIED", "payment confirmed", tid, sid)
                c.execute(
                    "UPDATE subscriptions SET period_end_ns = ?, last_provider_event_ns = ? WHERE"
                    " subscription_id = ?",
                    (ev.period_end_ns, ev.created_ns, sid),
                )
                return self._record(
                    c, ev, received_ns, "RECORDED", f"paid while {st}: status unchanged", tid, sid
                )
            target: SubStatus | None = None
            extra: dict[str, Any] = {}
            if ev.type is EventType.PAYMENT_FAILED and st is S.ACTIVE:
                target, extra = S.PAST_DUE, {"past_due_since_ns": received_ns}
            elif ev.type is EventType.REFUNDED:
                if ev.invoice_id:
                    c.execute(
                        "UPDATE invoices SET status = ?, updated_ns = ? WHERE invoice_id = ?",
                        ("REFUNDED" if ev.full_refund else "PARTIALLY_REFUNDED", received_ns, ev.invoice_id),
                    )
                if ev.full_refund and st is not S.EXPIRED:
                    target = S.REFUNDED
            elif ev.type is EventType.DISPUTE_OPENED and st not in (S.EXPIRED, S.REFUNDED, S.SUSPENDED):
                target = S.DISPUTED
            elif ev.type is EventType.DISPUTE_WON and st is S.DISPUTED:
                end = row["period_end_ns"]
                target = S.ACTIVE if end is not None and received_ns < int(end) else S.EXPIRED
            elif ev.type is EventType.DISPUTE_LOST and st is S.DISPUTED:
                target = S.SUSPENDED
            elif ev.type is EventType.CANCEL_AT_PERIOD_END and st in (
                S.ACTIVE,
                S.TRIAL,
                S.PAST_DUE,
                S.GRACE_PERIOD,
            ):
                target = S.CANCELED
            elif ev.type is EventType.PROVIDER_ENDED and st is not S.EXPIRED:
                end = row["period_end_ns"]
                ended = end is None or received_ns >= int(end)
                target = S.EXPIRED if ended or st not in (S.ACTIVE, S.TRIAL, S.CANCELED) else S.CANCELED
                if target is st:
                    target = None
            if target is None:
                c.execute(
                    "UPDATE subscriptions SET last_provider_event_ns = ? WHERE subscription_id = ?",
                    (ev.created_ns, sid),
                )
                return self._record(
                    c, ev, received_ns, "RECORDED", f"{ev.type} while {st}: status unchanged", tid, sid
                )
            self._move(
                c,
                row,
                target,
                received_ns,
                reason,
                event_id=ev.event_id,
                last_provider_event_ns=ev.created_ns,
                **extra,
            )
            return self._record(c, ev, received_ns, "APPLIED", f"{st} -> {target}", tid, sid)
