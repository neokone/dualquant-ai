"""Phase 9 gate (spec §23): no cross-tenant access, no activation on a forged webhook, no secret exposed."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import yaml

from dualquant.common.errors import BillingError, SecurityError, StorageError
from dualquant.live.modes import Environment
from dualquant.live.venue import VenueError, VenueErrorKind
from dualquant.platform.access import LiveAccess
from dualquant.platform.billing import BillingService, SubStatus, verify_stripe_signature
from dualquant.platform.connections import ConnectionService, ConnStatus, ProbeResult, okx_probe
from dualquant.platform.db import PlatformDB
from dualquant.platform.identity import (
    IdentityService,
    Permission,
    Principal,
    Role,
    totp,
)
from dualquant.platform.plans import (
    DEFAULT_CATALOG,
    BillingPolicy,
    Catalog,
    CatalogStore,
    load_catalog,
    load_policy,
)
from dualquant.platform.resilience import CircuitBreaker
from dualquant.platform.vault import LocalKeyring, SecretValue, SecretVault, ServiceGrant
from dualquant.platform.workers import AccountChecker

T0 = 1_790_000_000 * 10**9
DAY = 86_400 * 10**9
WEBHOOK_SECRET = "whsec_test_only"
API_SECRET = "okx-secret-VALUE-1234567890"


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> int:
        return self.now


def sellable_catalog() -> Catalog:
    doc = yaml.safe_load(DEFAULT_CATALOG.read_text())
    for p in doc["plans"]:
        p["owner_validated"] = "2026-10-24"
        p["price"]["amount_minor"] = 4900
        p["capital"]["min_usd"] = "100"
        p["capital"]["max_usd"] = "100000"
    return Catalog.model_validate(doc)


@dataclass
class P:
    tmp: Path
    clock: Clock
    db: PlatformDB
    vault: SecretVault
    keyring: LocalKeyring
    identity: IdentityService
    catalogs: CatalogStore
    policy: BillingPolicy
    billing: BillingService
    connections: ConnectionService
    access: LiveAccess

    def subscriber(self, name: str) -> tuple[Principal, str]:
        email = f"{name}@example.org"
        self.identity.create_subscriber(email, "correct horse battery", name)
        token = self.identity.login(email, "correct horse battery")
        return self.identity.principal(token), token

    def staff(self, roles: set[Role], *, strong: bool = True) -> Principal:
        admin_email = "admin@dualquant.test"
        if self.db.one("SELECT 1 FROM users WHERE email = ?", (admin_email,)) is None:
            self.identity.create_staff(admin_email, "admin password long", {Role.TECH_ADMIN}, by="bootstrap")
        admin = self.login_strong(admin_email, "admin password long")
        email = f"staff{len(self.db.query('SELECT 1 FROM users'))}@dualquant.test"
        self.identity.create_staff(email, "staff password long", roles, by=admin)
        if not strong:
            return self.identity.principal(self.identity.login(email, "staff password long"))
        return self.login_strong(email, "staff password long")

    def login_strong(self, email: str, password: str) -> Principal:
        weak = self.identity.principal(self.identity.login(email, password))
        row = self.db.one("SELECT totp_ref FROM users WHERE user_id = ?", (weak.user_id,))
        if row is None or row["totp_ref"] is None:
            seed = self.identity.enroll_totp(weak)
        else:
            grant = ServiceGrant("identity", weak.tenant_id, weak.user_id)
            seed = self.vault.open(str(row["totp_ref"]), grant)
        self.clock.now += 31 * 10**9  # a fresh TOTP step (codes are single use)
        code = totp(base64.b32decode(seed.reveal()), self.clock.now // 10**9 // 30)
        return self.identity.step_up(weak, code)

    def webhook(self, event: dict[str, Any], *, secret: str = WEBHOOK_SECRET, ts: int | None = None) -> str:
        body = json.dumps(event).encode()
        t = self.clock.now // 10**9 if ts is None else ts
        sig = hmac.new(secret.encode(), f"{t}.".encode() + body, hashlib.sha256).hexdigest()
        return self.billing.handle_stripe_webhook(body, f"t={t},v1={sig}", [WEBHOOK_SECRET])


@pytest.fixture
def p(tmp_path: Path) -> Iterator[P]:
    clock = Clock()
    db = PlatformDB(tmp_path / "platform.db")
    keyring = LocalKeyring(tmp_path / "keys" / "keyring.json")
    vault = SecretVault(tmp_path / "vault" / "vault.db", keyring, clock_ns=clock)
    identity = IdentityService(db, vault, clock_ns=clock)
    catalogs = CatalogStore(db)
    catalogs.publish(sellable_catalog(), actor="test", at_ns=T0)
    policy = load_policy()
    billing = BillingService(db, catalogs, policy, identity, clock_ns=clock)
    connections = ConnectionService(db, vault, identity, billing, catalogs, clock_ns=clock)
    access = LiveAccess(db, identity, billing, catalogs, policy, clock_ns=clock)
    connections.on_equity(access.record_verified_equity)  # as Platform.open wires it
    yield P(tmp_path, clock, db, vault, keyring, identity, catalogs, policy, billing, connections, access)
    vault.close()
    db.close()


def invoice_paid(
    sub: str,
    *,
    eid: str = "evt_1",
    amount: int = 4900,
    currency: str = "usd",
    start: int = T0,
    end: int = T0 + 30 * DAY,
    created: int = T0,
) -> dict[str, Any]:
    return {
        "id": eid,
        "type": "invoice.paid",
        "created": created // 10**9,
        "data": {
            "object": {
                "id": f"in_{eid}",
                "subscription": sub,
                "customer": "cus_1",
                "amount_paid": amount,
                "currency": currency,
                "lines": {"data": [{"period": {"start": start // 10**9, "end": end // 10**9}}]},
            }
        },
    }


def link(our: str, provider_sub: str = "sub_p1", eid: str = "evt_link") -> dict[str, Any]:
    return {
        "id": eid,
        "type": "checkout.session.completed",
        "created": T0 // 10**9,
        "data": {"object": {"subscription": provider_sub, "client_reference_id": our, "customer": "cus_1"}},
    }


def paid_tenant(p: P, name: str = "alice") -> tuple[Principal, str]:
    principal, _ = p.subscriber(name)
    sid = p.billing.start(principal, "PRO")
    assert p.webhook(link(sid, f"sub_{name}", f"evt_link_{name}")) == "APPLIED"
    assert p.webhook(invoice_paid(f"sub_{name}", eid=f"evt_paid_{name}")) == "APPLIED"
    return principal, sid


def creds() -> dict[str, SecretValue]:
    return {
        "api_key": SecretValue("ak-1"),
        "secret": SecretValue(API_SECRET),
        "passphrase": SecretValue("pp-1"),
    }


def probe_with(perms: set[str], ip: bool = True) -> Any:
    def probe(exchange: str, env: Environment, c: dict[str, SecretValue]) -> ProbeResult:
        assert c["secret"].reveal() == API_SECRET  # the validator got the sealed key back
        return ProbeResult("uid-42", frozenset(perms), ip, "acctLv=2,posMode=net_mode")

    return probe


# identity and isolation ---------------------------------------------------------------------


def test_plans_on_disk_are_not_sellable_until_the_owner_sets_prices() -> None:
    shipped = load_catalog()
    assert {pl.plan_id for pl in shipped.plans} == {"STARTER", "PRO", "VIP", "INSTITUTIONAL"}
    assert not any(pl.sellable for pl in shipped.plans)
    assert all(pl.sellable for pl in sellable_catalog().plans)


def test_unvalidated_plan_cannot_be_bought(tmp_path: Path) -> None:
    db = PlatformDB(tmp_path / "x.db")
    vault = SecretVault(tmp_path / "v.db", LocalKeyring(tmp_path / "k.json"))
    identity = IdentityService(db, vault)
    catalogs = CatalogStore(db)
    catalogs.publish(load_catalog(), actor="test", at_ns=T0)
    billing = BillingService(db, catalogs, load_policy(), identity)
    identity.create_subscriber("a@x.org", "correct horse battery", "a")
    principal = identity.principal(identity.login("a@x.org", "correct horse battery"))
    with pytest.raises(BillingError, match="PLAN_NOT_SELLABLE"):
        billing.start(principal, "PRO")
    vault.close()
    db.close()


def test_a_subscriber_never_reaches_another_tenant(p: P) -> None:
    alice, _ = paid_tenant(p, "alice")
    bob, _ = paid_tenant(p, "bob")
    p.connections.connect(bob, "OKX", Environment.TESTNET, "bob demo", creds(), consent=True)
    for call in (
        lambda: p.connections.view(alice, bob.tenant_id),
        lambda: p.billing.history(alice, bob.tenant_id),
        lambda: p.identity.authorize(alice, Permission.VIEW_OWN, bob.tenant_id, action="X"),
    ):
        with pytest.raises(SecurityError, match="ACCESS_DENIED"):
            call()
    bob_account = p.connections.view(bob, bob.tenant_id)[0]["account_id"]
    with pytest.raises(SecurityError):  # the tenant comes from the session, never from the caller
        p.connections.revoke(alice, bob_account)
    with pytest.raises(SecurityError):
        p.connections.revoke(alice, bob_account, tenant_id=bob.tenant_id)
    denied = p.db.query("SELECT * FROM audit WHERE action = 'ACCESS_DENIED' AND actor = ?", (alice.actor,))
    assert len(denied) >= 4
    assert p.connections.view(bob, bob.tenant_id)[0]["status"] == ConnStatus.PENDING_VALIDATION


def test_staff_access_is_scoped_audited_and_privileged_needs_a_second_factor(p: P) -> None:
    bob, _ = paid_tenant(p, "bob")
    support = p.staff({Role.SUPPORT})
    assert p.billing.history(support, bob.tenant_id)  # status read: allowed and audited
    audited = p.db.query(
        "SELECT * FROM audit WHERE actor = ? AND action = 'SUBSCRIPTION_HISTORY' AND tenant_id = ?",
        (support.actor, bob.tenant_id),
    )
    assert audited
    with pytest.raises(SecurityError, match="permission"):
        p.billing.suspend(support, bob.tenant_id, "support cannot")
    billing_weak = p.staff({Role.BILLING_ADMIN}, strong=False)
    with pytest.raises(SecurityError, match="second factor"):
        p.billing.suspend(billing_weak, bob.tenant_id, "no 2FA")
    billing_admin = p.staff({Role.BILLING_ADMIN})
    p.billing.suspend(billing_admin, bob.tenant_id, "chargeback investigation")
    assert p.billing.rights(bob.tenant_id).status is SubStatus.SUSPENDED
    p.billing.reinstate(billing_admin, bob.tenant_id, "cleared")
    assert p.billing.rights(bob.tenant_id).status is SubStatus.ACTIVE
    with pytest.raises(SecurityError, match="BOOTSTRAP_USED"):
        p.identity.create_staff("x@dualquant.test", "staff password long", {Role.TECH_ADMIN}, by="bootstrap")
    with pytest.raises(SecurityError):  # a subscriber is never staff, whatever they ask
        p.identity.create_staff("y@dualquant.test", "staff password long", {Role.SUPPORT}, by=bob)


def test_sessions_lockout_and_disabled_tenants(p: P) -> None:
    alice, token = p.subscriber("alice")
    with pytest.raises(SecurityError, match="SESSION_INVALID"):
        p.identity.principal(token + "x")
    for _ in range(5):
        with pytest.raises(SecurityError, match="LOGIN_REFUSED"):
            p.identity.login("alice@example.org", "wrong password!!")
    with pytest.raises(SecurityError, match="LOGIN_REFUSED"):  # locked: even the right password
        p.identity.login("alice@example.org", "correct horse battery")
    p.clock.now += 16 * 60 * 10**9
    token2 = p.identity.login("alice@example.org", "correct horse battery")
    admin = p.staff({Role.TECH_ADMIN})
    p.identity.set_tenant_status(admin, alice.tenant_id, "DISABLED", "terms violation")
    for t in (token, token2):
        with pytest.raises(SecurityError, match="SESSION_INVALID"):
            p.identity.principal(t)
    p.clock.now += 13 * 3600 * 10**9
    p.identity.set_tenant_status(p.staff({Role.TECH_ADMIN}), alice.tenant_id, "ACTIVE", "ok")  # 2FA aged
    with pytest.raises(SecurityError, match="SESSION_INVALID"):  # expired after 12 h anyway
        p.identity.principal(token2)
    assert p.db.verify_audit() > 0


def test_totp_matches_rfc_6238_and_codes_are_single_use(p: P) -> None:
    assert totp(b"12345678901234567890", 59 // 30) == "287082"  # RFC 6238 appendix B, 6 digits
    assert totp(b"12345678901234567890", 1111111109 // 30) == "081804"
    alice, _ = p.subscriber("alice")
    seed = base64.b32decode(p.identity.enroll_totp(alice).reveal())
    code = totp(seed, p.clock.now // 10**9 // 30)
    strong = p.identity.step_up(alice, code)
    assert strong.strong_auth_ns == p.clock.now
    with pytest.raises(SecurityError, match="TOTP_REFUSED"):
        p.identity.step_up(alice, code)


def test_audit_trail_detects_tampering(p: P) -> None:
    paid_tenant(p)
    n = p.db.verify_audit()
    assert n > 5
    with p.db.tx() as c:
        c.execute("UPDATE audit SET detail = '{}' WHERE seq = 3")
    with pytest.raises(StorageError, match="AUDIT_BROKEN"):
        p.db.verify_audit()


# payments -----------------------------------------------------------------------------------


def test_forged_stale_or_unsigned_webhooks_activate_nothing(p: P) -> None:
    alice, _ = p.subscriber("alice")
    sid = p.billing.start(alice, "PRO")
    p.webhook(link(sid))
    with pytest.raises(SecurityError, match="WEBHOOK_SIGNATURE"):
        p.webhook(invoice_paid("sub_p1"), secret="attacker guess")
    with pytest.raises(SecurityError, match="WEBHOOK_STALE"):
        p.webhook(invoice_paid("sub_p1"), ts=p.clock.now // 10**9 - 3600)
    with pytest.raises(SecurityError, match="WEBHOOK_SIGNATURE"):
        p.billing.handle_stripe_webhook(
            json.dumps(invoice_paid("sub_p1")).encode(), "v1=abc", [WEBHOOK_SECRET]
        )
    body = json.dumps(invoice_paid("sub_p1")).encode()
    t = p.clock.now // 10**9
    sig = hmac.new(WEBHOOK_SECRET.encode(), f"{t}.".encode() + body, hashlib.sha256).hexdigest()
    with pytest.raises(SecurityError, match="WEBHOOK_SIGNATURE"):  # body changed after signing
        p.billing.handle_stripe_webhook(body.replace(b"4900", b"0001"), f"t={t},v1={sig}", [WEBHOOK_SECRET])
    assert not p.billing.rights(alice.tenant_id).active
    assert (
        p.billing.browser_return(alice, sid).status is SubStatus.PENDING_PAYMENT
    )  # "success" page != payment
    assert p.webhook(invoice_paid("sub_p1", amount=100)) == "REJECTED"  # wrong amount
    assert p.webhook(invoice_paid("sub_p1", eid="evt_2", currency="eur")) == "REJECTED"
    assert not p.billing.rights(alice.tenant_id).active
    assert p.webhook(invoice_paid("sub_p1", eid="evt_3")) == "APPLIED"
    assert p.billing.rights(alice.tenant_id).live_new_exposure
    assert p.webhook(invoice_paid("sub_p1", eid="evt_3")) == "DUPLICATE"


def test_secret_rotation_accepts_either_endpoint_secret() -> None:
    body = b"{}"
    sig = hmac.new(b"new", b"100." + body, hashlib.sha256).hexdigest()
    verify_stripe_signature(body, f"t=100,v1={sig}", ["old", "new"], now_s=100, tolerance_s=300)
    with pytest.raises(SecurityError):
        verify_stripe_signature(body, f"t=100,v1={sig}", ["old"], now_s=100, tolerance_s=300)


def test_late_payment_grace_and_expiry_block_new_live_positions(p: P) -> None:
    alice, _ = paid_tenant(p, "alice")
    failed = {
        "id": "evt_f",
        "type": "invoice.payment_failed",
        "created": (T0 + 30 * DAY) // 10**9,
        "data": {
            "object": {"id": "in_f", "subscription": "sub_alice", "amount_due": 4900, "currency": "usd"}
        },
    }
    p.clock.now = T0 + 30 * DAY
    assert p.webhook(failed) == "APPLIED"
    r = p.billing.rights(alice.tenant_id)
    assert r.status is SubStatus.PAST_DUE and r.active and not r.live_new_exposure and r.warning
    p.clock.now += 3 * DAY
    p.billing.advance()
    assert p.billing.rights(alice.tenant_id).status is SubStatus.GRACE_PERIOD
    p.clock.now += 7 * DAY
    p.billing.advance()
    assert p.billing.rights(alice.tenant_id).status is SubStatus.EXPIRED
    assert not p.billing.rights(alice.tenant_id).active
    # a late payment brings the rights back
    ev = invoice_paid(
        "sub_alice", eid="evt_late", start=p.clock.now, end=p.clock.now + 30 * DAY, created=p.clock.now
    )
    assert p.webhook(ev) == "APPLIED"
    assert p.billing.rights(alice.tenant_id).status is SubStatus.ACTIVE
    steps = [h["to_status"] for h in p.billing.history(alice, alice.tenant_id)]
    assert steps == ["PENDING_PAYMENT", "ACTIVE", "PAST_DUE", "GRACE_PERIOD", "EXPIRED", "ACTIVE"]


def test_out_of_order_events_do_not_regress_state(p: P) -> None:
    alice, _ = paid_tenant(p, "alice")
    old_fail = {
        "id": "evt_old",
        "type": "invoice.payment_failed",
        "created": (T0 - 3600 * 10**9) // 10**9,
        "data": {
            "object": {"id": "in_old", "subscription": "sub_alice", "amount_due": 4900, "currency": "usd"}
        },
    }
    assert p.webhook(old_fail) == "STALE"
    assert p.billing.rights(alice.tenant_id).status is SubStatus.ACTIVE


def test_cancel_refund_and_disputes(p: P) -> None:
    alice, _ = paid_tenant(p, "alice")
    cancel = {
        "id": "evt_c",
        "type": "customer.subscription.updated",
        "created": T0 // 10**9 + 1,
        "data": {"object": {"id": "sub_alice", "cancel_at_period_end": True}},
    }
    assert p.webhook(cancel) == "APPLIED"
    r = p.billing.rights(alice.tenant_id)
    assert r.status is SubStatus.CANCELED and r.live_new_exposure  # paid until period end
    p.clock.now = T0 + 30 * DAY
    p.billing.advance()
    assert p.billing.rights(alice.tenant_id).status is SubStatus.EXPIRED

    bob, _ = paid_tenant(p, "bob")
    dispute = {
        "id": "evt_d",
        "type": "charge.dispute.created",
        "created": p.clock.now // 10**9,
        "data": {"object": {"invoice": "in_evt_paid_bob"}},
    }
    assert p.webhook(dispute) == "APPLIED"
    assert p.billing.rights(bob.tenant_id).status is SubStatus.DISPUTED
    lost = {
        "id": "evt_dl",
        "type": "charge.dispute.closed",
        "created": p.clock.now // 10**9 + 1,
        "data": {"object": {"invoice": "in_evt_paid_bob", "status": "lost"}},
    }
    assert p.webhook(lost) == "APPLIED"
    assert p.billing.rights(bob.tenant_id).status is SubStatus.SUSPENDED
    renewal = invoice_paid(
        "sub_bob", eid="evt_x", end=p.clock.now + 30 * DAY, created=p.clock.now + 2 * 10**9
    )
    assert p.webhook(renewal) == "RECORDED"  # paid, but a lost dispute needs a person to reinstate

    carol, _ = paid_tenant(p, "carol")
    refund = {
        "id": "evt_r",
        "type": "charge.refunded",
        "created": p.clock.now // 10**9 + 2,
        "data": {
            "object": {
                "invoice": "in_evt_paid_carol",
                "amount": 4900,
                "amount_refunded": 4900,
                "currency": "usd",
            }
        },
    }
    assert p.webhook(refund) == "APPLIED"
    assert p.billing.rights(carol.tenant_id).status is SubStatus.REFUNDED
    assert (
        p.db.one("SELECT status FROM invoices WHERE invoice_id = 'in_evt_paid_carol'")["status"] == "REFUNDED"
    )


def test_no_card_data_is_ever_stored(p: P) -> None:
    paid_tenant(p)
    raw = (p.tmp / "platform.db").read_bytes() + (p.tmp / "platform.db-wal").read_bytes()
    for needle in (b"4242424242424242", b"cvc", b"card_number"):
        assert needle not in raw


# vault and connections ----------------------------------------------------------------------


def _all_bytes(root: Path) -> bytes:
    return b"".join(f.read_bytes() for f in root.rglob("*") if f.is_file())


def test_secrets_are_sealed_bound_and_never_exposed(p: P) -> None:
    alice, _ = paid_tenant(p)
    acc = p.connections.connect(alice, "OKX", Environment.TESTNET, "demo", creds(), consent=True)
    assert API_SECRET.encode() not in _all_bytes(p.tmp)  # not in the DB, the vault file or the WAL
    p.connections.validate(alice.tenant_id, acc, probe_with({"READ", "TRADE"}))
    view = json.dumps(p.connections.view(alice, alice.tenant_id))
    assert API_SECRET not in view and "ak-1" not in view and "pp-1" not in view
    assert (
        repr(SecretValue(API_SECRET)) == "SecretValue(***)" and API_SECRET not in f"{SecretValue(API_SECRET)}"
    )
    ref = p.db.one("SELECT secret_ref FROM connections WHERE account_id = ?", (acc,))["secret_ref"]
    with pytest.raises(SecurityError, match="SECRET_GRANT"):  # another account's grant does not open it
        p.vault.open(ref, ServiceGrant("execution-worker", alice.tenant_id, "acc_other"))
    # a sealed blob moved to another row does not decrypt (associated data binds it)
    with p.vault._lock:
        p.vault._conn.execute("UPDATE secrets SET account_id = 'acc_other' WHERE ref = ?", (ref,))
    with pytest.raises(SecurityError, match="SECRET_UNSEAL"):
        p.vault.open(ref, ServiceGrant("execution-worker", alice.tenant_id, "acc_other"))


def test_key_rotation_backup_and_restore(p: P) -> None:
    alice, _ = paid_tenant(p)
    acc = p.connections.connect(alice, "OKX", Environment.TESTNET, "demo", creds(), consent=True)
    ref = p.db.one("SELECT secret_ref FROM connections WHERE account_id = ?", (acc,))["secret_ref"]
    old = p.keyring.current_key_id()
    new = p.keyring.rotate()
    assert p.vault.rewrap(service="ops") >= 1
    assert p.vault.kek_ids_in_use() == {new}
    p.keyring.retire(old)
    grant = ServiceGrant("execution-worker", alice.tenant_id, acc)
    assert "secret" in json.loads(p.vault.open(ref, grant).reveal())
    p.vault.backup(p.tmp / "backup" / "vault.bak")
    assert SecretVault.verify_restore(p.tmp / "backup" / "vault.bak", p.keyring, p.tmp) >= 1
    other = LocalKeyring(p.tmp / "other-keys.json")
    with pytest.raises(StorageError, match="VAULT_RESTORE"):  # the backup alone opens nothing
        SecretVault.verify_restore(p.tmp / "backup" / "vault.bak", other, p.tmp)


def test_keyring_must_be_private(tmp_path: Path) -> None:
    path = tmp_path / "k.json"
    LocalKeyring(path)
    os.chmod(path, 0o644)
    with pytest.raises(SecurityError, match="KEYRING_PERMISSIONS"):
        LocalKeyring(path)


def test_withdraw_permission_is_refused_and_errors_hide_details(p: P) -> None:
    alice, _ = paid_tenant(p)
    acc = p.connections.connect(alice, "OKX", Environment.TESTNET, "demo", creds(), consent=True)
    assert p.connections.validate(alice.tenant_id, acc, probe_with({"READ", "TRADE", "WITHDRAW"})) is (
        ConnStatus.PERMISSION_MISMATCH
    )
    assert "API connection PERMISSION_MISMATCH" in p.access.decide(alice.tenant_id, acc).blockers

    def leaky(exchange: str, env: Environment, c: dict[str, SecretValue]) -> ProbeResult:
        raise VenueError(VenueErrorKind.AUTH, "50113", f"invalid sign for key {c['api_key'].reveal()}")

    assert p.connections.validate(alice.tenant_id, acc, leaky) is ConnStatus.ERROR
    row = p.connections.view(alice, alice.tenant_id)[0]
    assert row["last_error"] == "AUTH:50113" and "ak-1" not in json.dumps(row)


def test_okx_probe_reads_permissions_from_the_account_config_endpoint() -> None:
    seen: dict[str, Any] = {}

    def transport(
        method: str, url: str, headers: dict[str, str], body: bytes | None, timeout: float
    ) -> tuple[int, bytes]:
        seen.setdefault("urls", []).append(url)
        seen.update(method=method, headers=headers)
        if url.endswith("/api/v5/account/balance"):
            return 200, json.dumps({"code": "0", "data": [{"totalEq": "1234.5"}]}).encode()
        doc = {
            "code": "0",
            "data": [
                {"uid": "7", "perm": "read_only,trade", "ip": "1.2.3.4", "acctLv": "2", "posMode": "net_mode"}
            ],
        }
        return 200, json.dumps(doc).encode()

    res = okx_probe(transport)("OKX", Environment.TESTNET, creds())
    assert res == ProbeResult(
        "7", frozenset({"READ", "TRADE"}), True, "acctLv=2,posMode=net_mode", Decimal("1234.5")
    )
    assert seen["method"] == "GET" and [u.rsplit("/", 1)[1] for u in seen["urls"]] == ["config", "balance"]
    assert seen["headers"]["x-simulated-trading"] == "1"


def test_plan_limits_connections_and_revocation_is_immediate(p: P) -> None:
    alice, _ = paid_tenant(p)  # PRO: 2 connections
    a1 = p.connections.connect(alice, "OKX", Environment.TESTNET, "1", creds(), consent=True)
    p.connections.connect(alice, "OKX", Environment.TESTNET, "2", creds(), consent=True)
    with pytest.raises(BillingError, match="PLAN_CONNECTIONS"):
        p.connections.connect(alice, "OKX", Environment.TESTNET, "3", creds(), consent=True)
    with pytest.raises(SecurityError, match="CONSENT_REQUIRED"):
        p.connections.connect(alice, "OKX", Environment.TESTNET, "x", creds(), consent=False)
    revoked: list[tuple[str, str]] = []
    p.connections.on_revocation(lambda t, a, at: revoked.append((t, a)))
    ref = p.db.one("SELECT secret_ref FROM connections WHERE account_id = ?", (a1,))["secret_ref"]
    p.connections.revoke(alice, a1)
    assert revoked == [(alice.tenant_id, a1)]
    with pytest.raises(SecurityError, match="SECRET_MISSING"):
        p.vault.open(ref, ServiceGrant("execution-worker", alice.tenant_id, a1))
    with pytest.raises(SecurityError, match="CONNECTION_REVOKED"):
        p.access.worker_grant(alice.tenant_id, a1, reduce_only=True)
    p.connections.connect(alice, "OKX", Environment.TESTNET, "3", creds(), consent=True)  # slot freed


# from commercial state to execution ---------------------------------------------------------


def ready(p: P, env: Environment = Environment.TESTNET) -> tuple[Principal, str]:
    alice, _ = paid_tenant(p)
    acc = p.connections.connect(alice, "OKX", env, "main", creds(), consent=True)
    p.connections.validate(alice.tenant_id, acc, probe_with({"READ", "TRADE"}))
    p.access.declare_capital(alice, acc, Decimal("1000"))
    p.access.allocate_capital(alice, acc, Decimal("500"))
    p.access.record_verified_equity(alice.tenant_id, acc, Decimal("1010"), p.clock.now)
    return alice, acc


def test_a_paid_validated_funded_account_gets_one_scoped_authorization(p: P) -> None:
    alice, acc = ready(p)
    d = p.access.decide(alice.tenant_id, acc)
    assert d.live_allowed, d.blockers
    a = d.authorization
    assert (a.tenant_id, a.account_id, a.venue, a.environments) == (
        alice.tenant_id,
        acc,
        "OKX",
        {Environment.TESTNET},
    )
    assert a.subscription_active and "BTC-USDT-SWAP" in a.instruments
    assert p.access.worker_grant(alice.tenant_id, acc) == ServiceGrant(
        "execution-worker", alice.tenant_id, acc
    )


@pytest.mark.parametrize(
    ("change", "blocker"),
    [
        ("stale_equity", "verified equity is stale"),
        ("over_allocated", "allocated capital exceeds verified equity"),
        ("declared_diverges", "declared capital differs from verified equity"),
        ("below_band", "allocated capital outside the PRO band"),
        ("unpaid", "payment late: new LIVE positions are blocked"),
    ],
)
def test_capital_and_payment_blockers(p: P, change: str, blocker: str) -> None:
    alice, acc = ready(p)
    if change == "stale_equity":
        p.clock.now += 25 * 3600 * 10**9
    elif change == "over_allocated":
        p.access.allocate_capital(alice, acc, Decimal("2000"))
    elif change == "declared_diverges":
        p.access.declare_capital(alice, acc, Decimal("5000"))
    elif change == "below_band":
        p.access.allocate_capital(alice, acc, Decimal("50"))
    else:
        failed = {
            "id": "evt_f",
            "type": "invoice.payment_failed",
            "created": p.clock.now // 10**9 + 1,
            "data": {
                "object": {"id": "in_f", "subscription": "sub_alice", "amount_due": 4900, "currency": "usd"}
            },
        }
        p.webhook(failed)
    d = p.access.decide(alice.tenant_id, acc)
    assert blocker in d.blockers and not d.authorization.subscription_active
    with pytest.raises(SecurityError, match="LIVE_BLOCKED"):
        p.access.worker_grant(alice.tenant_id, acc)
    assert p.access.worker_grant(alice.tenant_id, acc, reduce_only=True)  # exits keep working


def test_production_needs_strong_consent_and_an_ip_restricted_key(p: P) -> None:
    alice, acc = ready(p, Environment.PRODUCTION)
    blockers = p.access.decide(alice.tenant_id, acc).blockers
    assert "no real-money consent" in blockers
    with pytest.raises(SecurityError, match="TOTP_REQUIRED"):
        p.connections.consent_production(alice, acc)
    seed = base64.b32decode(p.identity.enroll_totp(alice).reveal())
    strong = p.identity.step_up(alice, totp(seed, p.clock.now // 10**9 // 30))
    p.connections.consent_production(strong, acc)
    assert p.access.decide(alice.tenant_id, acc).live_allowed
    p.connections.validate(alice.tenant_id, acc, probe_with({"READ", "TRADE"}, ip=False))
    assert (
        "production key is not restricted to the server IP" in p.access.decide(alice.tenant_id, acc).blockers
    )


def test_account_checker_validates_new_keys_and_records_verified_equity(p: P) -> None:
    alice, _ = paid_tenant(p)
    acc = p.connections.connect(alice, "OKX", Environment.TESTNET, "main", creds(), consent=True)
    calls: list[str] = []

    def probe(exchange: str, env: Environment, c: dict[str, SecretValue]) -> ProbeResult:
        calls.append(exchange)
        return ProbeResult("uid-42", frozenset({"READ", "TRADE"}), True, "acctLv=2", Decimal("1500"))

    checker = AccountChecker(p.db, p.connections, probe, clock_ns=p.clock)
    rep = checker.run_once()
    assert rep.by_status == {"CONNECTED_TRADING": 1} and calls == ["OKX"]
    assert p.access.capital(alice.tenant_id, acc).verified_equity_usd == Decimal("1500")
    assert checker.run_once().checked == 0  # not due again before the re-check interval
    p.clock.now += 7 * 3600 * 10**9
    assert checker.run_once().checked == 1


def test_account_checker_survives_a_venue_outage_without_hammering_it(p: P) -> None:
    accounts = []
    for name in ("alice", "bob", "carol", "dave"):
        t, _ = paid_tenant(p, name)
        accounts.append(p.connections.connect(t, "OKX", Environment.TESTNET, "m", creds(), consent=True))
    calls = {"n": 0}

    def down(exchange: str, env: Environment, c: dict[str, SecretValue]) -> ProbeResult:
        calls["n"] += 1
        raise VenueError(VenueErrorKind.TRANSIENT, "HTTP503", "maintenance")

    checker = AccountChecker(
        p.db,
        p.connections,
        down,
        breaker=CircuitBreaker(threshold=2, cooldown_s=60.0, clock=lambda: 0.0),
        clock_ns=p.clock,
    )
    rep = checker.run_once()
    assert rep.by_status == {"DEGRADED": 4} and calls["n"] == 2  # two real calls, then the circuit opened
    rows = p.db.query("SELECT last_error FROM connections ORDER BY account_id")
    assert {r["last_error"] for r in rows} == {"TRANSIENT:HTTP503", "TRANSIENT:CIRCUIT_OPEN"}


def test_catalog_cache_still_detects_a_stored_body_edit(p: P) -> None:
    first = p.catalogs.get(1)
    assert p.catalogs.get(1) is first  # parsed once
    with p.db.tx() as c:
        c.execute("UPDATE plan_catalogs SET body = replace(body, '4900', '4800') WHERE version = 1")
    with pytest.raises(BillingError, match="PLAN_CATALOG_TAMPERED"):
        p.catalogs.get(1)
