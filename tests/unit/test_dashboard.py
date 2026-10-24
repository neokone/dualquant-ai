"""Dashboard, alerts and performance views: right data to the right person, no secret, honest labels."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import urllib.request
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import pytest

from dualquant.common.errors import SecurityError
from dualquant.live.modes import Environment, ExecutionMode
from dualquant.live.orders import OrderState
from dualquant.platform.alerts import Alert, AlertKind, AlertService, Severity, TelegramChannel, render
from dualquant.platform.connections import ProbeResult
from dualquant.platform.dashboard import DashboardApp, RateLimiter, Request, Response, serve
from dualquant.platform.identity import Role, totp
from dualquant.platform.performance import Snapshot, summary
from dualquant.platform.service import Platform
from dualquant.platform.vault import SecretValue
from tests.unit.test_platform import DAY, T0, WEBHOOK_SECRET, Clock, invoice_paid, link, sellable_catalog

PASSWORD = "correct horse battery"
API_SECRET = "dashboard-secret-ZZZ-0987654321"


class Client:
    def __init__(self, app: DashboardApp, ip: str = "10.0.0.1") -> None:
        self.app, self.ip, self.cookie = app, ip, ""

    def call(self, method: str, path: str, body: Any = None, *, csrf: bool = True, **hdr: str) -> Response:
        headers = {k.lower().replace("_", "-"): v for k, v in hdr.items()}
        if self.cookie:
            headers["cookie"] = self.cookie
        if csrf:
            headers["x-dualquant-request"] = "1"
        raw = b"" if body is None else (body if isinstance(body, bytes) else json.dumps(body).encode())
        resp = self.app.handle(Request(method, path, headers, raw, self.ip))
        cookie = resp.headers.get("Set-Cookie")
        if cookie:
            self.cookie = cookie.split(";")[0]
        return resp

    def json(self, method: str, path: str, body: Any = None, **kw: Any) -> tuple[int, Any]:
        r = self.call(method, path, body, **kw)
        return r.status, json.loads(r.body)

    def login(self, email: str, password: str = PASSWORD, code: str | None = None) -> int:
        body = {"email": email, "password": password} | ({"totp": code} if code else {})
        return self.call("POST", "/api/login", body).status


@pytest.fixture
def env(tmp_path: Path) -> Iterator[tuple[Platform, DashboardApp, Clock]]:
    clock = Clock()
    p = Platform.open(tmp_path, catalog=sellable_catalog(), clock_ns=clock)
    app = DashboardApp(p, webhook_secrets=[WEBHOOK_SECRET], api_limit=RateLimiter(10_000, 1.0))
    yield p, app, clock
    p.close()


def signed(clock: Clock, event: dict[str, Any], secret: str = WEBHOOK_SECRET) -> tuple[bytes, str]:
    body = json.dumps(event).encode()
    t = clock.now // 10**9
    sig = hmac.new(secret.encode(), f"{t}.".encode() + body, hashlib.sha256).hexdigest()
    return body, f"t={t},v1={sig}"


def subscribed(p: Platform, app: DashboardApp, clock: Clock, name: str) -> Client:
    p.identity.create_subscriber(f"{name}@example.org", PASSWORD, name)
    c = Client(app, ip=f"10.0.1.{len(name)}")
    assert c.login(f"{name}@example.org") == 200
    status, doc = c.json("POST", "/api/subscribe", {"plan_id": "PRO"})
    assert status == 200, doc
    hook = Client(app, ip="3.3.3.3")
    for ev in (
        link(doc["subscription_id"], f"sub_{name}", f"evt_l_{name}"),
        invoice_paid(f"sub_{name}", eid=f"evt_p_{name}"),
    ):
        body, sig = signed(clock, ev)
        assert hook.call("POST", "/api/webhooks/stripe", body, csrf=False, stripe_signature=sig).status == 200
    return c


def staff_client(p: Platform, app: DashboardApp, clock: Clock, roles: set[Role]) -> Client:
    uid = p.identity.create_staff("boss@dualquant.test", "staff password long", roles, by="bootstrap")
    row = p.db.one("SELECT tenant_id FROM users WHERE user_id = ?", (uid,))
    weak = p.identity.principal(p.identity.login("boss@dualquant.test", "staff password long"))
    seed = base64.b32decode(p.identity.enroll_totp(weak).reveal())
    assert row is not None
    c = Client(app, ip="10.9.9.9")
    clock.now += 31 * 10**9
    assert c.login("boss@dualquant.test", "staff password long", totp(seed, clock.now // 10**9 // 30)) == 200
    return c


def test_login_cookie_headers_and_subscriber_view(env: tuple[Platform, DashboardApp, Clock]) -> None:
    p, app, clock = env
    alice = subscribed(p, app, clock, "alice")
    r = alice.call("POST", "/api/login", {"email": "alice@example.org", "password": PASSWORD})
    cookie = r.headers["Set-Cookie"]
    assert all(flag in cookie for flag in ("HttpOnly", "Secure", "SameSite=Strict"))
    assert (
        r.headers["X-Frame-Options"] == "DENY"
        and "default-src 'self'" in r.headers["Content-Security-Policy"]
    )
    status, me = alice.json("GET", "/api/me")
    assert status == 200
    assert me["subscription"]["status"] == "ACTIVE" and me["subscription"]["live_new_exposure"]
    assert me["plan"]["software_fee"] == {"amount_minor": 4900, "currency": "USD", "period": "MONTH"}
    assert "aucun rendement n'est promis" in me["disclaimer"]
    assert Client(app).call("GET", "/api/me").status == 401


def test_state_changes_need_the_csrf_header(env: tuple[Platform, DashboardApp, Clock]) -> None:
    p, app, clock = env
    alice = subscribed(p, app, clock, "alice")
    assert alice.call("POST", "/api/subscribe", {"plan_id": "PRO"}, csrf=False).status == 403
    assert (
        alice.call(
            "POST", "/api/login", {"email": "alice@example.org", "password": PASSWORD}, csrf=False
        ).status
        == 403
    )


def test_subscribers_never_see_admin_views_or_other_tenants(
    env: tuple[Platform, DashboardApp, Clock],
) -> None:
    p, app, clock = env
    alice = subscribed(p, app, clock, "alice")
    bob = subscribed(p, app, clock, "bob")
    _, bob_me = bob.json("GET", "/api/me")
    assert alice.call("GET", "/api/admin/tenants").status == 403
    assert alice.call("GET", f"/api/admin/tenants/{bob_me['tenant_id']}").status == 403
    assert (
        alice.call("POST", f"/api/admin/tenants/{bob_me['tenant_id']}/suspend", {"reason": "x"}).status == 403
    )
    _, alice_me = alice.json("GET", "/api/me")
    assert alice_me["tenant_id"] != bob_me["tenant_id"]
    support = staff_client(p, app, clock, {Role.SUPPORT, Role.BILLING_ADMIN})
    status, doc = support.json("GET", "/api/admin/tenants")
    assert status == 200 and {t["tenant_id"] for t in doc["tenants"]} == {
        alice_me["tenant_id"],
        bob_me["tenant_id"],
    }
    assert (
        support.json("POST", f"/api/admin/tenants/{bob_me['tenant_id']}/suspend", {"reason": "test"})[0]
        == 200
    )
    assert bob.json("GET", "/api/me")[1]["subscription"]["status"] == "SUSPENDED"
    audit = p.db.query(
        "SELECT action FROM audit WHERE action LIKE 'ADMIN_%' OR action = 'SUBSCRIPTION_SUSPEND'"
    )
    assert {r["action"] for r in audit} >= {"ADMIN_TENANT_LIST", "SUBSCRIPTION_SUSPEND"}


def test_no_secret_in_any_response(env: tuple[Platform, DashboardApp, Clock]) -> None:
    p, app, clock = env
    alice = subscribed(p, app, clock, "alice")
    status, doc = alice.json(
        "POST",
        "/api/connections",
        {
            "exchange": "OKX",
            "environment": "TESTNET",
            "label": "demo",
            "api_key": "AK-visible-nowhere",
            "secret": API_SECRET,
            "passphrase": "PP-hidden",
            "consent": True,
        },
    )
    assert status == 200
    acc = doc["account_id"]

    def probe(exchange: str, e: Environment, c: dict[str, SecretValue]) -> ProbeResult:
        return ProbeResult("uid-1", frozenset({"READ", "TRADE"}), True, "acctLv=2")

    _, me = alice.json("GET", "/api/me")
    p.connections.validate(me["tenant_id"], acc, probe)
    alice.json("POST", f"/api/connections/{acc}/capital", {"declared_usd": "1000", "allocated_usd": "500"})
    staff = staff_client(p, app, clock, {Role.SUPPORT})
    bodies = [
        alice.call("GET", "/api/me").body,
        staff.call("GET", "/api/admin/tenants").body,
        staff.call("GET", f"/api/admin/tenants/{me['tenant_id']}").body,
    ]
    for b in bodies:
        for needle in (
            API_SECRET,
            "AK-visible-nowhere",
            "PP-hidden",
            PASSWORD,
            "staff password long",
            alice.cookie.split("=")[1],
            staff.cookie.split("=")[1],
        ):
            assert needle.encode() not in b
    assert b"VERIFIED_ACCOUNT_EQUITY" in bodies[0] and b"equity" not in bodies[1]  # admin views omit balances


def test_forged_webhook_over_http_activates_nothing(env: tuple[Platform, DashboardApp, Clock]) -> None:
    p, app, clock = env
    p.identity.create_subscriber("eve@example.org", PASSWORD, "eve")
    eve = Client(app)
    eve.login("eve@example.org")
    sid = eve.json("POST", "/api/subscribe", {"plan_id": "PRO"})[1]["subscription_id"]
    body, sig = signed(clock, link(sid, "sub_eve"))
    assert eve.call("POST", "/api/webhooks/stripe", body, csrf=False, stripe_signature=sig).status == 200
    body, sig = signed(clock, invoice_paid("sub_eve"), secret="guessed")
    assert eve.call("POST", "/api/webhooks/stripe", body, csrf=False, stripe_signature=sig).status == 400
    status, ret = eve.json("GET", f"/api/checkout-return?subscription_id={sid}")
    assert status == 200 and ret["status"] == "PENDING_PAYMENT"
    assert eve.json("GET", "/api/me")[1]["subscription"]["active"] is False


def test_login_rate_limit_and_hidden_internal_errors(env: tuple[Platform, DashboardApp, Clock]) -> None:
    _, app, _ = env
    app.login_limit = RateLimiter(3, 60.0)
    c = Client(app, ip="6.6.6.6")
    codes = [c.login("nobody@example.org", "wrong password!!") for _ in range(4)]
    assert codes == [401, 401, 401, 429]

    def boom(req: Request) -> Response:
        raise RuntimeError("database password is hunter2")

    app._route = boom  # type: ignore[method-assign]
    r = app.handle(Request("GET", "/x", {}))
    assert r.status == 500 and b"hunter2" not in r.body and json.loads(r.body)["ref"]


def test_real_http_server_serves_health_and_page(env: tuple[Platform, DashboardApp, Clock]) -> None:
    _, app, _ = env
    server = serve(app, "127.0.0.1", 0)
    try:
        port = server.server_address[1]
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=5) as resp:
            assert json.loads(resp.read()) == {"ok": True}
            assert resp.headers["X-Content-Type-Options"] == "nosniff"
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5) as resp:
            assert b'<script src="/app.js"' in resp.read()
    finally:
        server.shutdown()
        server.server_close()


# alerts --------------------------------------------------------------------------------------


def alert(**kw: Any) -> Alert:
    base: dict[str, Any] = {
        "tenant_id": "t1",
        "mode": ExecutionMode.PAPER,
        "kind": AlertKind.SIGNAL,
        "severity": Severity.INFO,
        "title": "BTC entry intent",
        "at_ns": T0,
    }
    return Alert(**(base | kw))


def test_alert_labels_say_simulated_or_real_and_keep_intent_apart() -> None:
    text = render(alert(reference_price=Decimal("60000"), price_source="OKX bbo"))
    assert text.startswith("[PAPER · SIMULÉ]")
    assert "aucun ordre n'est envoyé" in text and "pas forcément le prix d'exécution" in text
    live = render(
        alert(
            mode=ExecutionMode.LIVE,
            kind=AlertKind.ORDER,
            order_state=OrderState.ACKNOWLEDGED,
            title="BTC buy acknowledged",
        )
    )
    assert live.startswith("[LIVE · RÉEL]") and "statut confirmé par la venue : ACKNOWLEDGED" in live
    assert render(alert(mode=ExecutionMode.TESTNET)).startswith("[TESTNET · DÉMO]")


@pytest.mark.parametrize(
    "kw",
    [
        {"title": "Signal garanti sur BTC"},
        {"title": "risk-free trade"},
        {"title": "ordre exécuté"},  # PAPER: nothing was executed
        {
            "mode": ExecutionMode.LIVE,
            "kind": AlertKind.ORDER,
            "order_state": OrderState.SUBMITTING,
            "title": "order executed",
        },
        {"kind": AlertKind.ORDER, "title": "order sent"},  # no confirmed state
        {"reference_price": Decimal("1")},  # no price source
    ],
)
def test_alert_wording_rules(kw: dict[str, Any], tmp_path: Path) -> None:
    p = Platform.open(tmp_path, catalog=sellable_catalog())
    try:
        with pytest.raises(SecurityError):
            AlertService(p.db).emit(alert(**kw))
    finally:
        p.close()


def test_confirmed_live_fill_may_say_executed_and_channels_follow_the_plan(tmp_path: Path) -> None:
    p = Platform.open(tmp_path, catalog=sellable_catalog())
    try:
        sent: list[tuple[str, bytes]] = []
        token = SecretValue("123456:SECRET-BOT-TOKEN")
        ch = TelegramChannel(token, "42", post=lambda url, body: sent.append((url, body)) or 200)  # type: ignore[func-returns-value]
        svc = AlertService(p.db)
        with pytest.raises(SecurityError, match="ALERT_CHANNEL_PLAN"):
            svc.subscribe("t1", ch, ("EMAIL",))
        svc.subscribe("t1", ch, ("EMAIL", "TELEGRAM"))
        svc.emit(
            alert(
                mode=ExecutionMode.LIVE,
                kind=AlertKind.ORDER,
                order_state=OrderState.FILLED,
                title="BTC buy executed at the venue",
            )
        )
        assert len(sent) == 1 and "SECRET-BOT-TOKEN" in sent[0][0]
        assert parse_qs(sent[0][1].decode())["text"][0].startswith("[LIVE · RÉEL]")
        assert svc.recent("t1")[0]["order_state"] == "FILLED"

        def failing(url: str, body: bytes) -> int:
            raise OSError(f"cannot reach {url}")

        bad = TelegramChannel(token, "42", post=failing)
        with pytest.raises(SecurityError) as exc:
            bad.send("x")
        assert "SECRET-BOT-TOKEN" not in str(exc.value) and repr(token) == "SecretValue(***)"
    finally:
        p.close()


def test_alert_flood_is_stored_but_not_pushed(tmp_path: Path) -> None:
    p = Platform.open(tmp_path, catalog=sellable_catalog())
    try:
        count = [0]

        def post(url: str, body: bytes) -> int:
            count[0] += 1
            return 200

        svc = AlertService(p.db, clock_ns=lambda: T0)
        svc.subscribe("t1", TelegramChannel(SecretValue("tok"), "1", post=post), ("TELEGRAM",))
        for k in range(40):
            svc.emit(alert(title=f"intent {k}"))
        svc.emit(alert(title="kill switch tripped", kind=AlertKind.RISK, severity=Severity.CRITICAL))
        assert count[0] == 31 and len(svc.recent("t1", 100)) == 41  # critical always pushed
    finally:
        p.close()


# performance --------------------------------------------------------------------------------


def snap(
    at_s: int,
    realized: str,
    unrealized: str = "0",
    fees: str = "0",
    mode: ExecutionMode = ExecutionMode.PAPER,
    equity: str = "1000",
) -> Snapshot:
    return Snapshot(
        "t1",
        "a1",
        "ENGINE_A_CRYPTO",
        mode,
        T0 + at_s * 10**9,
        Decimal(realized),
        Decimal(unrealized),
        Decimal(fees),
        Decimal(0),
        Decimal(equity),
        Decimal(0),
        Decimal(0),
        10,
        8,
        1,
    )


def test_rates_use_exact_windows_and_never_a_single_tick() -> None:
    series = [snap(0, "0"), snap(3000, "10", fees="1"), snap(3600, "12", "3", "1.5", equity="1013.5")]
    s = summary(series, Decimal("500"), T0 + 3600 * 10**9)
    assert s["nature"] == "SIMULATED" and s["pnl"]["net_usd"] == "13.5"
    by = {w["window"]: w for w in s["windows"]}
    assert by["60s"]["status"] == "not enough history" and by["900s"]["status"] == "not enough history"
    assert by["3600s"]["seconds"] == "3600" and by["3600s"]["net_usd_per_second"] == "0.003750"
    assert by["all"]["net_pnl_usd"] == "13.5"
    assert all(t["status"] == "NOT DEMONSTRATED" for t in s["targets"])
    assert s["return_on_allocated"] == "0.0270" and s["fill_rate"] == "0.800"


def test_targets_need_a_full_day_and_say_observed_or_simulated() -> None:
    day = [snap(0, "0", mode=ExecutionMode.LIVE), snap(86_400, "20000", mode=ExecutionMode.LIVE)]
    s = summary(day, None, T0 + DAY)
    assert s["nature"] == "OBSERVED"
    assert [t["status"] for t in s["targets"]][:1] == ["OBSERVED over 86400s"]
    assert s["targets"][-1]["status"] == "NOT DEMONSTRATED"  # 0.23 USD/s is not 10


def test_dashboard_reads_only_recent_history_with_identical_results(tmp_path: Path) -> None:
    from dualquant.platform.db import PlatformDB
    from dualquant.platform.performance import PerformanceStore

    db = PlatformDB(tmp_path / "p.db")
    store = PerformanceStore(db)
    full = []
    for i in range(0, 3 * 86_400, 600):  # three days every 10 min, with a drawdown on day one
        eq = 1000 + (i // 600) % 37 - (300 if 20_000 < i < 30_000 else 0)
        s = snap(i, str(i // 6000), equity=str(eq))
        full.append(s)
    store.record_many(full[:100])
    for s in full[100:]:
        store.record(s)
    now = T0 + 3 * 86_400 * 10**9
    recent = store.points("t1", "a1", "ENGINE_A_CRYPTO", ExecutionMode.PAPER, now)
    hist = store.history("t1", "a1", "ENGINE_A_CRYPTO", ExecutionMode.PAPER)
    assert hist is not None and len(recent) <= 5
    assert summary(recent, Decimal(500), now, hist) == summary(full, Decimal(500), now)
    assert store.streams("t1") == [("a1", "ENGINE_A_CRYPTO", ExecutionMode.PAPER)]
    with pytest.raises(ValueError, match="time order"):
        store.record(snap(60, "1"))
    late = T0 + 10 * 86_400 * 10**9  # quiet stream: only the latest snapshot qualifies
    assert [s.at_ns for s in store.points("t1", "a1", "ENGINE_A_CRYPTO", ExecutionMode.PAPER, late)] == [
        full[-1].at_ns
    ]
    late_view = summary(
        store.points("t1", "a1", "ENGINE_A_CRYPTO", ExecutionMode.PAPER, late), None, late, hist
    )
    assert late_view == summary(full, None, late)
    db.close()
