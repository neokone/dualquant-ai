"""Subscriber and admin dashboard over HTTP (spec §17.1, §17.4, §17.7, deliverable 25).

``DashboardApp.handle`` is a pure request -> response function (tested without sockets);
:func:`serve` puts it behind the standard library's threaded HTTP server, bound to localhost by
default. TLS is terminated by the reverse proxy in front (see docs/OPERATIONS.md); session cookies
are ``HttpOnly; Secure; SameSite=Strict`` and every state-changing request must carry the
``X-DualQuant-Request`` header, which a cross-site form cannot set.

What a response may contain: statuses, plan rights, non-secret connection facts, the three
capitals, performance, alerts. What it never contains: keys, secrets, signatures, passwords, TOTP
seeds, session tokens of others. The admin views also leave out balances.
"""

from __future__ import annotations

import json
import secrets
import socket
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

from dualquant.common.errors import BillingError, DualQuantError, SecurityError
from dualquant.live.modes import Environment
from dualquant.platform.identity import PLATFORM_TENANT, Permission, Principal, session_hash
from dualquant.platform.performance import summary
from dualquant.platform.resilience import Admission, RateLimiter
from dualquant.platform.service import Platform
from dualquant.platform.vault import SecretValue

COOKIE = "dq_session"
CSRF_HEADER = "x-dualquant-request"
MAX_BODY = 64 * 1024
SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action"
    " 'self'",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
    "Strict-Transport-Security": "max-age=31536000",
}
STATUS_OF = {
    "SESSION_INVALID": 401,
    "LOGIN_REFUSED": 401,
    "TOTP_REFUSED": 401,
    "RATE_LIMITED": 429,
    "WEBHOOK_SIGNATURE": 400,
    "WEBHOOK_STALE": 400,
    "WEBHOOK_MALFORMED": 400,
}


@dataclass(frozen=True, slots=True)
class Request:
    method: str
    path: str
    headers: dict[str, str]  # lower-case names
    body: bytes = b""
    client_ip: str = "127.0.0.1"


@dataclass(slots=True)
class Response:
    status: int
    body: bytes
    content_type: str = "application/json"
    headers: dict[str, str] = field(default_factory=dict)


def _json(status: int, doc: Any, **headers: str) -> Response:
    return Response(
        status, json.dumps(doc, default=str, separators=(",", ":")).encode(), headers=dict(headers)
    )


def _cookies(header: str) -> dict[str, str]:
    out = {}
    for part in header.split(";"):
        k, _, v = part.strip().partition("=")
        if k:
            out[k] = v
    return out


class DashboardApp:
    def __init__(
        self,
        platform: Platform,
        *,
        webhook_secrets: list[str],
        secure_cookies: bool = True,
        login_limit: RateLimiter | None = None,
        api_limit: RateLimiter | None = None,
        tenant_limit: RateLimiter | None = None,
    ) -> None:
        self.p = platform
        self._webhook_secrets = webhook_secrets
        self._secure = secure_cookies
        self.login_limit = login_limit or RateLimiter(10, 60.0)
        self.api_limit = api_limit or RateLimiter(50, 1.0)
        self.tenant_limit = tenant_limit or RateLimiter(100, 1.0)  # all sessions of one tenant together
        self.errors: deque[str] = deque(maxlen=1000)

    # plumbing ----------------------------------------------------------------------------------

    def handle(self, req: Request) -> Response:
        try:
            resp = self._route(req)
        except SecurityError as exc:
            resp = _json(STATUS_OF.get(exc.code, 403), {"error": exc.code})
        except BillingError as exc:
            resp = _json(409, {"error": exc.code, "detail": exc.message})
        except DualQuantError as exc:
            resp = _json(400, {"error": exc.code})
        except (ValueError, KeyError, TypeError, InvalidOperation) as exc:
            resp = _json(400, {"error": "BAD_REQUEST", "detail": type(exc).__name__})
        except Exception as exc:  # never leak internals; keep an id to find it in our own log
            ref = secrets.token_hex(6)
            self.errors.append(f"{ref}: {type(exc).__name__}")
            resp = _json(500, {"error": "INTERNAL", "ref": ref})
        resp.headers = {**SECURITY_HEADERS, **resp.headers}
        return resp

    def _body(self, req: Request) -> dict[str, Any]:
        if len(req.body) > MAX_BODY:
            raise ValueError("body too large")
        if not req.body:
            return {}
        doc = json.loads(req.body)
        if not isinstance(doc, dict):
            raise TypeError("a JSON object is expected")
        return doc

    def _principal(self, req: Request) -> tuple[Principal, str]:
        token = _cookies(req.headers.get("cookie", "")).get(COOKIE, "")
        # the session limit is checked before any database lookup, so a flood costs one hash each
        if not self.api_limit.allow(session_hash(token)):
            raise SecurityError("RATE_LIMITED", "too many requests")
        principal = self.p.identity.principal(token)
        if not self.tenant_limit.allow(principal.tenant_id):
            raise SecurityError("RATE_LIMITED", "too many requests")
        if req.method != "GET" and req.headers.get(CSRF_HEADER) != "1":
            raise SecurityError("CSRF", "state-changing requests need the X-DualQuant-Request header")
        return principal, token

    def _cookie(self, token: str, max_age: int) -> str:
        flags = "; Secure" if self._secure else ""
        return f"{COOKIE}={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age={max_age}{flags}"

    def _route(self, req: Request) -> Response:  # noqa: PLR0911, PLR0912 (route table)
        url = urlsplit(req.path)
        path, query = url.path.rstrip("/") or "/", parse_qs(url.query)
        parts = path.strip("/").split("/")
        m = req.method
        if m == "GET" and path == "/healthz":
            return _json(200, {"ok": True})
        if m == "GET" and path == "/":
            return Response(200, PAGE.encode(), "text/html; charset=utf-8")
        if m == "GET" and path == "/app.js":
            return Response(200, SCRIPT.encode(), "text/javascript; charset=utf-8")
        if m == "POST" and path == "/api/webhooks/stripe":
            outcome = self.p.billing.handle_stripe_webhook(
                req.body, req.headers.get("stripe-signature", ""), self._webhook_secrets
            )
            return _json(200, {"outcome": outcome})
        if m == "POST" and path == "/api/login":
            if req.headers.get(CSRF_HEADER) != "1":
                raise SecurityError("CSRF", "login needs the X-DualQuant-Request header")
            if not self.login_limit.allow(req.client_ip):
                raise SecurityError("RATE_LIMITED", "too many login attempts")
            b = self._body(req)
            token = self.p.identity.login(str(b["email"]), str(b["password"]), b.get("totp"))
            return _json(200, {"ok": True}, **{"Set-Cookie": self._cookie(token, 12 * 3600)})
        principal, _ = self._principal(req)
        if m == "POST" and path == "/api/logout":
            self.p.identity.logout(principal)
            return _json(200, {"ok": True}, **{"Set-Cookie": self._cookie("", 0)})
        if m == "POST" and path == "/api/step-up":
            self.p.identity.step_up(principal, str(self._body(req)["totp"]))
            return _json(200, {"ok": True})
        if m == "GET" and path == "/api/me":
            return _json(200, self.subscriber_view(principal))
        if m == "POST" and path == "/api/subscribe":
            b = self._body(req)
            sid = self.p.billing.start(principal, str(b["plan_id"]), trial=bool(b.get("trial", False)))
            return _json(200, {"subscription_id": sid})
        if m == "GET" and path == "/api/checkout-return":
            rights = self.p.billing.browser_return(principal, query.get("subscription_id", [""])[0])
            return _json(
                200, {"status": rights.status, "note": "only the provider's confirmation grants rights"}
            )
        if m == "POST" and path == "/api/connections":
            b = self._body(req)
            creds = {k: SecretValue(str(b.pop(k))) for k in ("api_key", "secret", "passphrase")}
            acc = self.p.connections.connect(
                principal,
                str(b["exchange"]),
                Environment(b["environment"]),
                str(b.get("label", "")),
                creds,
                consent=b.get("consent") is True,
            )
            return _json(200, {"account_id": acc, "status": "PENDING_VALIDATION"})
        if m == "POST" and len(parts) == 4 and parts[:2] == ["api", "connections"] and parts[3] == "revoke":
            self.p.connections.revoke(principal, parts[2])
            return _json(200, {"ok": True})
        if m == "POST" and len(parts) == 4 and parts[:2] == ["api", "connections"] and parts[3] == "capital":
            b = self._body(req)
            if "declared_usd" in b:
                self.p.access.declare_capital(principal, parts[2], Decimal(str(b["declared_usd"])))
            if "allocated_usd" in b:
                self.p.access.allocate_capital(principal, parts[2], Decimal(str(b["allocated_usd"])))
            return _json(200, {"ok": True})
        if m == "GET" and path == "/api/admin/tenants":
            limit = min(int(query.get("limit", ["100"])[0]), 500)
            offset = int(query.get("offset", ["0"])[0])
            return _json(200, self.admin_list(principal, limit, offset))
        if m == "GET" and len(parts) == 4 and parts[:3] == ["api", "admin", "tenants"]:
            return _json(200, self.admin_tenant(principal, parts[3]))
        if (
            m == "POST"
            and len(parts) == 5
            and parts[:3] == ["api", "admin", "tenants"]
            and parts[4] == "suspend"
        ):
            self.p.billing.suspend(principal, parts[3], str(self._body(req)["reason"]))
            return _json(200, {"ok": True})
        return _json(404, {"error": "NOT_FOUND"})

    # views -------------------------------------------------------------------------------------

    def subscriber_view(self, principal: Principal) -> dict[str, Any]:
        tid = principal.tenant_id
        self.p.identity.authorize(principal, Permission.VIEW_OWN, tid, action="DASHBOARD")
        sub = self.p.billing.current(tid)
        rights = self.p.billing.rights(tid)
        plan_doc: dict[str, Any] | None = None
        if rights.plan_id is not None and rights.catalog_version is not None:
            catalog = self.p.catalogs.get(rights.catalog_version)
            plan = catalog.plan(rights.plan_id)
            plan_doc = {
                "plan_id": plan.plan_id,
                "catalog_version": catalog.version,
                "software_fee": {
                    "amount_minor": plan.price.amount_minor,
                    "currency": catalog.currency,
                    "period": plan.price.period,
                },
                "entitlements": plan.model_dump(mode="json", exclude={"price", "owner_validated"}),
            }
        accounts = []
        for conn in self.p.connections.view(principal, tid):
            acc = conn["account_id"]
            item: dict[str, Any] = {"connection": conn}
            if conn["status"] not in ("REVOKED", "EXPIRED"):
                decision = self.p.access.decide(tid, acc)
                item["live"] = {"allowed": decision.live_allowed, "blockers": list(decision.blockers)}
            cap = self.p.access.capital(tid, acc)
            item["capital"] = {
                "DECLARED_CAPITAL": cap.declared_usd,
                "VERIFIED_ACCOUNT_EQUITY": cap.verified_equity_usd,
                "verified_ns": cap.verified_ns,
                "BOT_ALLOCATED_CAPITAL": cap.allocated_usd,
            }
            accounts.append(item)
        perf = []
        now = self.p.clock_ns()
        for acc, engine, mode in self.p.performance.streams(tid):
            cap = self.p.access.capital(tid, acc)
            recent = self.p.performance.points(tid, acc, engine, mode, now)
            hist = self.p.performance.history(tid, acc, engine, mode)
            s = summary(recent, cap.allocated_usd, now, hist)
            perf.append({"account_id": acc, "engine": engine, **s})
        return {
            "tenant_id": tid,
            "subscription": {
                "status": rights.status,
                "active": rights.active,
                "live_new_exposure": rights.live_new_exposure,
                "warning": rights.warning,
                "period_end_ns": None if sub is None else sub["period_end_ns"],
            },
            "plan": plan_doc,
            "accounts": accounts,
            "performance": perf,
            "alerts": self.p.alerts.recent(tid, 20),
            "disclaimer": "Les frais du logiciel ne sont pas des résultats de trading ; aucun rendement"
            " n'est promis.",
        }

    def _tenant_status(self, tenant_id: str) -> dict[str, Any]:
        t = self.p.db.one(
            "SELECT tenant_id, name, status, created_ns FROM tenants WHERE tenant_id = ?", (tenant_id,)
        )
        if t is None:
            raise SecurityError("TENANT_UNKNOWN", tenant_id)
        rights = self.p.billing.rights(tenant_id)
        conns = self.p.db.query(
            "SELECT account_id, exchange, environment, status, scopes, ip_restricted, last_check_ns,"
            " last_error"
            " FROM connections WHERE tenant_id = ?",
            (tenant_id,),
        )
        n_alerts = self.p.db.one(
            "SELECT COUNT(*) AS n FROM alerts WHERE tenant_id = ? AND severity != 'INFO'", (tenant_id,)
        )
        return {
            **dict(t),
            "subscription": {"status": rights.status, "plan_id": rights.plan_id, "warning": rights.warning},
            "connections": [dict(c) for c in conns],
            "open_alerts": 0 if n_alerts is None else int(n_alerts["n"]),
        }

    def admin_list(self, principal: Principal, limit: int, offset: int) -> dict[str, Any]:
        self.p.identity.authorize(principal, Permission.VIEW_TENANT_STATUS, "*", action="ADMIN_TENANT_LIST")
        rows = self.p.db.query(
            "SELECT tenant_id FROM tenants WHERE tenant_id != ? ORDER BY created_ns LIMIT ? OFFSET ?",
            (PLATFORM_TENANT, limit, offset),
        )
        return {"tenants": [self._tenant_status(str(r["tenant_id"])) for r in rows]}

    def admin_tenant(self, principal: Principal, tenant_id: str) -> dict[str, Any]:
        self.p.identity.authorize(
            principal, Permission.VIEW_TENANT_STATUS, tenant_id, action="ADMIN_TENANT_VIEW"
        )
        return self._tenant_status(tenant_id)


class DashboardServer(ThreadingHTTPServer):
    admission: Admission
    request_queue_size = 1024  # listen backlog: bursts wait in the kernel, not in Python threads
    dropped_connections = 0

    def handle_error(self, request: Any, client_address: Any) -> None:
        if isinstance(sys.exc_info()[1], ConnectionError):  # the client went away: nothing to fix
            self.dropped_connections += 1
            return
        super().handle_error(request, client_address)


def serve(
    app: DashboardApp,
    host: str = "127.0.0.1",
    port: int = 8080,
    *,
    admission: Admission | None = None,
    tarpit_s: float = 1.0,
    tarpit_slots: int = 256,
) -> DashboardServer:
    """Start the HTTP server (TLS comes from the reverse proxy). Returns it; call ``shutdown`` to stop.

    ``admission`` bounds the requests handled at once (default 32, 2 s wait): beyond that the server
    answers 503 with ``Retry-After`` instead of queueing without limit.

    A 429 is held ``tarpit_s`` before it is sent, outside admission: refusing costs the server little
    CPU, so a client that ignores ``Retry-After`` would otherwise keep the process busy refusing it
    (measured: one tenant flooding on 20 connections lifted the others' p95 from 12 to 450 ms). At
    most ``tarpit_slots`` connections are held at once; beyond that the 429 closes the connection.
    """
    gate = admission or Admission(32, 2.0)
    held = threading.BoundedSemaphore(tarpit_slots)

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "dualquant"
        sys_version = ""

        def setup(self) -> None:
            super().setup()
            # headers and body leave in two writes: without this, Nagle's algorithm holds the body
            # until the client's delayed ACK (up to 40 ms per response on keep-alive connections)
            self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

        def _do(self) -> None:
            size = int(self.headers.get("Content-Length") or 0)
            if size > MAX_BODY:
                self.send_error(413)
                return
            body = self.rfile.read(size) if size else b""
            headers = {k.lower(): v for k, v in self.headers.items()}
            # the last X-Forwarded-For entry is the one our own proxy wrote; earlier ones are the
            # client's word and would let anyone dodge the per-IP login limit
            ip = headers.get("x-forwarded-for", self.client_address[0]).split(",")[-1].strip()
            if not gate.enter():
                resp = _json(503, {"error": "OVERLOADED"}, **{"Retry-After": "1"})
                resp.headers = {**SECURITY_HEADERS, **resp.headers}
            else:
                try:
                    resp = app.handle(Request(self.command, self.path, headers, body, ip))
                finally:
                    gate.leave()
            if resp.status == 429:
                resp.headers = {**resp.headers, "Retry-After": "1"}
                if held.acquire(blocking=False):
                    try:
                        time.sleep(tarpit_s)
                    finally:
                        held.release()
                else:
                    self.close_connection = True
                    resp.headers = {**resp.headers, "Connection": "close"}
            self.send_response(resp.status)
            self.send_header("Content-Type", resp.content_type)
            self.send_header("Content-Length", str(len(resp.body)))
            for k, v in resp.headers.items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(resp.body)

        do_GET = _do
        do_POST = _do

        def log_message(self, format: str, *args: Any) -> None:
            return  # access logs would carry cookies or paths with ids; the audit trail records actions

    server = DashboardServer((host, port), Handler)
    server.admission = gate
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, name="dashboard", daemon=True).start()
    return server


PAGE = """<!doctype html>
<html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>DualQuant</title><script src="/app.js" defer></script></head>
<body><main><h1>DualQuant</h1>
<form id="login"><input name="email" type="email" placeholder="email" required>
<input name="password" type="password" placeholder="mot de passe" required>
<input name="totp" inputmode="numeric" placeholder="code 2FA (optionnel)">
<button>Connexion</button></form>
<section id="view" hidden><h2>Abonnement</h2><pre id="sub"></pre>
<h2>Comptes et API</h2><pre id="accounts"></pre>
<h2>Performances</h2><pre id="perf"></pre><h2>Alertes</h2><pre id="alerts"></pre></section>
</main></body></html>
"""

SCRIPT = """"use strict";
const H = {"Content-Type": "application/json", "X-DualQuant-Request": "1"};
async function load() {
  const r = await fetch("/api/me", {credentials: "same-origin"});
  if (!r.ok) return;
  const me = await r.json();
  document.getElementById("login").hidden = true;
  document.getElementById("view").hidden = false;
  const sub = {subscription: me.subscription, plan: me.plan};
  document.getElementById("sub").textContent = JSON.stringify(sub, null, 2);
  document.getElementById("accounts").textContent = JSON.stringify(me.accounts, null, 2);
  document.getElementById("perf").textContent = JSON.stringify(me.performance, null, 2);
  document.getElementById("alerts").textContent = me.alerts.map(a => a.body).join("\\n\\n");
}
document.getElementById("login").addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = new FormData(e.target);
  const body = {email: f.get("email"), password: f.get("password")};
  if (f.get("totp")) body.totp = f.get("totp");
  const opts = {method: "POST", headers: H, body: JSON.stringify(body), credentials: "same-origin"};
  const r = await fetch("/api/login", opts);
  if (r.ok) load(); else alert("Connexion refusée");
});
load();
"""
