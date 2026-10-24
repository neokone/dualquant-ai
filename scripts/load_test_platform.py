"""Capacity test of the subscriber platform (spec §17.8, deliverable 35): real HTTP, real SQLite.

    poetry run python -I scripts/load_test_platform.py            # documented profiles
    poetry run python -I scripts/load_test_platform.py --quick    # small run, a few seconds per phase

The server runs in its own process (``--serve``) with the production defaults of the dashboard
(per-session, per-tenant and per-IP limits, 32 requests in flight, 2 s admission wait); the clients
run in other processes so they do not share its interpreter lock. Each user has its own synthetic
client IP in ``X-Forwarded-For``, as the reverse proxy would write it.

The catalog used here carries TEST prices (49 USD) so subscriptions can be paid by signed test
webhooks; they are not the product's prices, which the owner has not set. No venue is called: the
connection checker gets an instant fake probe, and the connections are OKX TESTNET placeholders.

Profiles (to be validated with the product owner; they are not measurements of real users):

- P0 registration: 5,000 accounts (scrypt hashing on 4 threads);
- P1 activation: 1,000 of them log in, subscribe, connect one OKX testnet key, and 2,000 signed
  webhooks (checkout + first invoice) arrive from 50 concurrent senders, 20 % delivered twice;
  one day of 1-minute performance snapshots is recorded for each of the 1,000 accounts;
- P2 dashboard: 500 users connected at once (keep-alive), each loading ``/api/me`` every 2 s;
- P3 saturation: the same 500 users without any pause;
- P4 peak: P2 plus 1,000 renewal webhooks (+20 % duplicates) from 100 senders plus one tenant
  flooding the API from 20 threads;
- P5 crash: SIGKILL of the server, restart, time to the first answer, audit trail re-verified,
  state counted;
- P6 account checks: one pass of the account checker over the 1,000 connections.
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import hashlib
import hmac
import http.client
import json
import multiprocessing as mp
import os
import random
import secrets
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from decimal import Decimal
from pathlib import Path
from typing import Any

import numpy as np
import yaml

ROOT = Path(__file__).resolve().parents[1]
WEBHOOK_SECRET = "whsec_load_test_only"  # noqa: S105 (test-only value, never a real secret)
PASSWORD = "load test password 0001"  # noqa: S105 (synthetic accounts)
PRICE_MINOR = 4900
DAY_S = 86_400
TICKS = os.sysconf("SC_CLK_TCK")


# server -----------------------------------------------------------------------------------------


def test_catalog() -> Any:
    from dualquant.platform.plans import DEFAULT_CATALOG, Catalog

    doc = yaml.safe_load(DEFAULT_CATALOG.read_text())
    for p in doc["plans"]:
        p["owner_validated"] = "LOAD TEST ONLY"
        p["price"]["amount_minor"] = PRICE_MINOR
        p["capital"]["min_usd"] = "100"
        p["capital"]["max_usd"] = "100000"
    return Catalog.model_validate(doc)


def serve_main(data: Path, keyring: Path, stats_file: Path) -> int:
    from dualquant.platform.dashboard import DashboardApp, serve
    from dualquant.platform.resilience import Admission
    from dualquant.platform.service import Platform, tune_allocator
    from dualquant.platform.vault import LocalKeyring

    tuned = tune_allocator() if os.environ.get("DQ_LOAD_UNTUNED") != "1" else False
    t0 = time.perf_counter()
    platform = Platform.open(data, keyring=LocalKeyring(keyring), catalog=test_catalog())
    opened = time.perf_counter()
    audit_rows = platform.db.verify_audit()
    verified = time.perf_counter()
    app = DashboardApp(platform, webhook_secrets=[WEBHOOK_SECRET])
    server = serve(app, port=0, admission=Admission(32, 2.0))
    start = {
        "port": server.server_address[1],
        "open_s": opened - t0,
        "audit_verify_s": verified - opened,
        "audit_rows": audit_rows,
        "allocator_tuned": tuned,
    }
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    while not stop.is_set():
        g = server.admission
        doc = {
            **start,
            "inflight": g.inflight,
            "peak_inflight": g.peak,
            "admitted": g.admitted,
            "refused_503": g.refused,
            "refused_429_session": app.api_limit.refused,
            "refused_429_tenant": app.tenant_limit.refused,
            "refused_429_login": app.login_limit.refused,
            "internal_errors": len(app.errors),
        }
        tmp = stats_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(doc))
        tmp.replace(stats_file)
        stop.wait(0.25)
    server.shutdown()
    platform.close()
    return 0


class Server:
    def __init__(self, data: Path, keyring: Path) -> None:
        self.data, self.keyring = data, keyring
        self.stats_file = data.parent / "server_stats.json"

    def start(self) -> float:
        self.stats_file.unlink(missing_ok=True)
        t0 = time.perf_counter()
        cmd = [
            sys.executable,
            "-I",
            __file__,
            "--serve",
            str(self.data),
            str(self.keyring),
            str(self.stats_file),
        ]
        self.proc = subprocess.Popen(cmd)  # noqa: S603 (our own script)
        while not self.stats_file.exists():
            if self.proc.poll() is not None:
                raise RuntimeError("server exited at start")
            time.sleep(0.01)
        self.port = int(self.stats()["port"])
        while True:  # first successful answer
            try:
                c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
                c.request("GET", "/healthz")
                if c.getresponse().status == 200:
                    c.close()
                    return time.perf_counter() - t0
            except OSError:
                time.sleep(0.01)

    def stats(self) -> dict[str, Any]:
        for _ in range(100):
            try:
                doc: dict[str, Any] = json.loads(self.stats_file.read_text())
                return doc
            except (OSError, json.JSONDecodeError):
                time.sleep(0.01)
        raise RuntimeError("no server stats")

    def usage(self) -> dict[str, float]:
        stat = Path(f"/proc/{self.proc.pid}/stat").read_text().rsplit(")", 1)[1].split()
        status = dict(
            line.split(":", 1) for line in Path(f"/proc/{self.proc.pid}/status").read_text().splitlines()
        )
        return {
            "cpu_s": (int(stat[11]) + int(stat[12])) / TICKS,
            "rss_mb": int(status["VmRSS"].split()[0]) / 1024,
            "hwm_mb": int(status["VmHWM"].split()[0]) / 1024,
            "threads": int(status["Threads"]),
        }

    def stop(self) -> None:
        self.proc.send_signal(signal.SIGTERM)
        self.proc.wait(30)

    def kill(self) -> None:
        self.proc.kill()
        self.proc.wait(30)


class Sampler:
    """Peak RSS, thread count and in-flight requests of the server while a phase runs."""

    def __init__(self, server: Server, start_at: float | None = None) -> None:
        """``start_at`` (wall clock): wait until then, so set-up time is not counted in the rates."""
        self.server, self.start_at = server, start_at
        self.peak: dict[str, float] = {}
        self._stop = threading.Event()

    @staticmethod
    def machine_busy_s() -> float:
        f = [int(x) for x in Path("/proc/stat").read_text().split("\n", 1)[0].split()[1:]]
        return (sum(f) - f[3] - f[4]) / TICKS  # all CPU time but idle and iowait

    def __enter__(self) -> Sampler:
        if self.start_at is not None:
            time.sleep(max(0.0, self.start_at - time.time()))
        self.machine0 = self.machine_busy_s()
        self.cpu0 = self.server.usage()["cpu_s"]
        self.t0 = time.perf_counter()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        return self

    def _run(self) -> None:
        while not self._stop.is_set():
            u = self.server.usage()
            s = self.server.stats()
            for k, v in (("rss_mb", u["rss_mb"]), ("threads", u["threads"]), ("inflight", s["inflight"])):
                self.peak[k] = max(self.peak.get(k, 0), v)
            self._stop.wait(0.2)

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        self._thread.join()
        self.wall_s = time.perf_counter() - self.t0
        self.cpu_s = self.server.usage()["cpu_s"] - self.cpu0
        self.machine_s = self.machine_busy_s() - self.machine0

    def report(self) -> dict[str, Any]:
        return {
            "wall_s": round(self.wall_s, 2),
            "server_cpu_s": round(self.cpu_s, 2),
            "server_cpu_cores": round(self.cpu_s / self.wall_s, 2),
            "machine_busy_cores": round(self.machine_s / self.wall_s, 2),
            "server_peak_rss_mb": round(self.peak.get("rss_mb", 0), 1),
            "server_peak_threads": int(self.peak.get("threads", 0)),
            "peak_inflight": int(self.peak.get("inflight", 0)),
        }


# clients ----------------------------------------------------------------------------------------


class Conn:
    def __init__(self, port: int, ip: str, cookie: str = "") -> None:
        self.port, self.ip, self.cookie = port, ip, cookie
        self.retries = 0
        self.c = http.client.HTTPConnection("127.0.0.1", port, timeout=30)

    def call(
        self, method: str, path: str, body: Any = None, *, retry: bool = False, **extra: str
    ) -> tuple[int, bytes, float]:
        """One request; with ``retry``, a 503 is retried after its Retry-After (latency covers all)."""
        t0 = time.perf_counter()
        for _ in range(30):
            status, data, _ = self._once(method, path, body, **extra)
            if status != 503 or not retry:
                break
            self.retries += 1
            time.sleep(1.0)
        return status, data, (time.perf_counter() - t0) * 1000

    def _once(self, method: str, path: str, body: Any = None, **extra: str) -> tuple[int, bytes, float]:
        headers = {"X-Forwarded-For": self.ip, "X-DualQuant-Request": "1", **extra}
        if self.cookie:
            headers["Cookie"] = self.cookie
        raw = b"" if body is None else (body if isinstance(body, bytes) else json.dumps(body).encode())
        if raw:
            headers["Content-Type"] = "application/json"
        t0 = time.perf_counter()
        try:
            self.c.request(method, path, raw or None, headers)
            r = self.c.getresponse()
            data = r.read()
            status = r.status
            cookie = r.getheader("Set-Cookie")
            if cookie:
                self.cookie = cookie.split(";")[0]
            if r.getheader("Connection", "").lower() == "close":
                self.reconnect()
        except (OSError, http.client.HTTPException):
            status, data = 0, b""
            self.reconnect()
        return status, data, (time.perf_counter() - t0) * 1000

    def reconnect(self) -> None:
        self.c.close()
        self.c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)


def _threads(n: int, fn: Any, items: list[Any]) -> list[Any]:
    with cf.ThreadPoolExecutor(n) as ex:
        return list(ex.map(fn, items))


def activate_users(port: int, users: list[tuple[str, str]]) -> list[dict[str, Any]]:
    """Log in, subscribe to PRO, connect a testnet key. Returns cookie, ids and latencies per user."""

    def one(u: tuple[str, str]) -> dict[str, Any]:
        email, ip = u
        c = Conn(port, ip)
        out: dict[str, Any] = {"email": email, "ip": ip, "lat": {}}
        st, _, ms = c.call("POST", "/api/login", {"email": email, "password": PASSWORD}, retry=True)
        out["lat"]["login"] = (st, ms)
        st, body, ms = c.call("POST", "/api/subscribe", {"plan_id": "PRO"}, retry=True)
        out["lat"]["subscribe"] = (st, ms)
        out["subscription_id"] = json.loads(body).get("subscription_id") if st == 200 else None
        key = {"api_key": "ak-test", "secret": secrets.token_hex(16), "passphrase": "pp-test"}
        st, body, ms = c.call(
            "POST",
            "/api/connections",
            {"exchange": "OKX", "environment": "TESTNET", "label": "load", "consent": True, **key},
            retry=True,
        )
        out["lat"]["connect"] = (st, ms)
        out["account_id"] = json.loads(body).get("account_id") if st == 200 else None
        out["cookie"] = c.cookie
        out["retries_503"] = c.retries
        c.c.close()
        return out

    return _threads(64, one, users)


def sign(event: dict[str, Any]) -> tuple[bytes, str]:
    body = json.dumps(event).encode()
    t = int(time.time())
    sig = hmac.new(WEBHOOK_SECRET.encode(), f"{t}.".encode() + body, hashlib.sha256).hexdigest()
    return body, f"t={t},v1={sig}"


def send_webhooks(
    port: int, chains: list[list[dict[str, Any]]], concurrency: int
) -> list[tuple[str, int, str, float]]:
    """Each chain is delivered in order (as a provider does per object); chains run concurrently."""

    def one(chain: list[dict[str, Any]]) -> list[tuple[str, int, str, float]]:
        c = Conn(port, "3.18.12.63")
        res = []
        for ev in chain:
            body, sig = sign(ev)
            st, data, ms = c.call(
                "POST", "/api/webhooks/stripe", body, retry=True, **{"Stripe-Signature": sig}
            )
            outcome = json.loads(data).get("outcome", json.loads(data).get("error", "")) if data else ""
            res.append((ev["id"], st, str(outcome), ms))
        c.c.close()
        return res

    return [r for chain in _threads(concurrency, one, chains) for r in chain]


def poll_users(
    port: int, users: list[tuple[str, str]], start_at: float, duration: float, think_s: float
) -> list[tuple[float, float, int]]:
    """Each user loads /api/me, waits ``think_s``, again, until the end. Returns (t, ms, status)."""

    def one(u: tuple[str, str]) -> list[tuple[float, float, int]]:
        cookie, ip = u
        c = Conn(port, ip, cookie)
        rng = random.Random(ip)  # noqa: S311 (jitter, not security)
        time.sleep(max(0.0, start_at - time.time()) + rng.uniform(0, think_s or 0.01))
        out = []
        while time.time() < start_at + duration:
            st, _, ms = c.call("GET", "/api/me")
            out.append((time.time() - start_at, ms, st))
            if think_s:
                time.sleep(think_s)
        c.c.close()
        return out

    return [r for lst in _threads(len(users), one, users) for r in lst]


def flood_tenant(port: int, cookie: str, ip: str, start_at: float, duration: float, n: int) -> dict[str, int]:
    def one(_: int) -> dict[str, int]:
        c = Conn(port, ip, cookie)
        time.sleep(max(0.0, start_at - time.time()))
        counts: dict[str, int] = {}
        while time.time() < start_at + duration:
            st, _, _ = c.call("GET", "/api/me")
            counts[str(st)] = counts.get(str(st), 0) + 1
        c.c.close()
        return counts

    total: dict[str, int] = {}
    for d in _threads(n, one, list(range(n))):
        for k, v in d.items():
            total[k] = total.get(k, 0) + v
    return total


# measurement helpers ----------------------------------------------------------------------------


def latency(ms: list[float]) -> dict[str, float]:
    if not ms:
        return {"n": 0}
    a = np.asarray(ms)
    return {
        "n": len(a),
        "p50_ms": round(float(np.percentile(a, 50)), 1),
        "p95_ms": round(float(np.percentile(a, 95)), 1),
        "p99_ms": round(float(np.percentile(a, 99)), 1),
        "max_ms": round(float(a.max()), 1),
    }


def statuses(codes: list[Any]) -> dict[str, int]:
    out: dict[str, int] = {}
    for c in codes:
        out[str(c)] = out.get(str(c), 0) + 1
    return dict(sorted(out.items()))


def split(items: list[Any], n: int) -> list[list[Any]]:
    return [items[i::n] for i in range(n)]


def link_event(sid: str, psub: str) -> dict[str, Any]:
    return {
        "id": f"evt_link_{psub}",
        "type": "checkout.session.completed",
        "created": int(time.time()),
        "data": {"object": {"subscription": psub, "client_reference_id": sid, "customer": f"cus_{psub}"}},
    }


def paid_event(psub: str, eid: str, start_s: int, end_s: int) -> dict[str, Any]:
    return {
        "id": eid,
        "type": "invoice.paid",
        "created": int(time.time()),
        "data": {
            "object": {
                "id": f"in_{eid}",
                "subscription": psub,
                "customer": f"cus_{psub}",
                "amount_paid": PRICE_MINOR,
                "currency": "usd",
                "lines": {"data": [{"period": {"start": start_s, "end": end_s}}]},
            }
        },
    }


def with_duplicates(
    chains: list[list[dict[str, Any]]], share: float, rng: random.Random
) -> list[list[dict[str, Any]]]:
    """Deliver ``share`` of the events a second time, right after the first delivery."""
    out = []
    for chain in chains:
        c = []
        for ev in chain:
            c.append(ev)
            if rng.random() < share:
                c.append(ev)
        out.append(c)
    return out


# phases -----------------------------------------------------------------------------------------


def register(data: Path, keyring: Path, n: int) -> tuple[list[str], dict[str, Any]]:
    from dualquant.platform.service import Platform
    from dualquant.platform.vault import LocalKeyring

    p = Platform.open(data, keyring=LocalKeyring(keyring), catalog=test_catalog())
    emails = [f"user{i:05d}@load.test" for i in range(n)]
    lat: list[float] = []

    def one(email: str) -> None:
        t0 = time.perf_counter()
        p.identity.create_subscriber(email, PASSWORD, email.split("@", maxsplit=1)[0])
        lat.append((time.perf_counter() - t0) * 1000)

    t0 = time.perf_counter()
    _threads(4, one, emails)
    wall = time.perf_counter() - t0
    p.close()
    return emails, {"accounts": n, "wall_s": round(wall, 1), "per_s": round(n / wall, 1), **latency(lat)}


def record_history(
    data: Path, keyring: Path, accounts: list[tuple[str, str]], minutes: int
) -> dict[str, Any]:
    """One day of 1-minute cumulative snapshots per account, written one tick at a time."""
    from dualquant.live.modes import ExecutionMode
    from dualquant.platform.performance import Snapshot
    from dualquant.platform.service import Platform
    from dualquant.platform.vault import LocalKeyring

    p = Platform.open(data, keyring=LocalKeyring(keyring), catalog=test_catalog())
    now = time.time_ns()
    rng = np.random.default_rng(7)
    pnl = np.zeros(len(accounts))
    lat = []
    t0 = time.perf_counter()
    for m in range(minutes, 0, -1):
        pnl += rng.normal(0, 0.05, len(accounts))
        at = now - m * 60 * 10**9
        tick = [
            Snapshot(
                tid,
                acc,
                "ENGINE_A_CRYPTO",
                ExecutionMode.PAPER,
                at,
                Decimal(f"{v:.4f}"),
                Decimal(0),
                Decimal("0.5"),
                Decimal(0),
                Decimal(f"{1000 + v:.4f}"),
                Decimal(0),
                Decimal(0),
                minutes - m,
                minutes - m,
                0,
            )
            for (tid, acc), v in zip(accounts, pnl, strict=True)
        ]
        t1 = time.perf_counter()
        p.performance.record_many(tick)
        lat.append((time.perf_counter() - t1) * 1000)
    wall = time.perf_counter() - t0
    p.close()
    return {
        "snapshots": minutes * len(accounts),
        "per_tick_accounts": len(accounts),
        "wall_s": round(wall, 1),
        "tick_write": latency(lat),
    }


def check_accounts(data: Path, keyring: Path) -> dict[str, Any]:
    from dualquant.platform.connections import ProbeResult
    from dualquant.platform.resilience import RateLimiter
    from dualquant.platform.service import Platform
    from dualquant.platform.vault import LocalKeyring
    from dualquant.platform.workers import AccountChecker

    p = Platform.open(data, keyring=LocalKeyring(keyring), catalog=test_catalog())

    def probe(exchange: str, env: Any, creds: Any) -> ProbeResult:
        return ProbeResult("uid-test", frozenset({"READ", "TRADE"}), True, "acctLv=2", Decimal("1000"))

    checker = AccountChecker(p.db, p.connections, probe, pace=RateLimiter(10**9, 1.0), batch=5000)
    t0 = time.perf_counter()
    rep = checker.run_once()
    wall = time.perf_counter() - t0
    p.close()
    return {
        "checked": rep.checked,
        "by_status": rep.by_status,
        "wall_s": round(wall, 2),
        "per_s": round(rep.checked / wall, 1) if wall else None,
        "note": "instant fake probe: measures our side only; the production pace is 10 venue calls/s",
    }


def count_state(data: Path) -> dict[str, int]:
    db = sqlite3.connect(f"file:{data / 'platform.db'}?mode=ro", uri=True)
    q = {
        "tenants": "SELECT COUNT(*) FROM tenants WHERE tenant_id != 'platform'",
        "active_subscriptions": "SELECT COUNT(*) FROM subscriptions WHERE status = 'ACTIVE'",
        "payment_events": "SELECT COUNT(*) FROM payment_events",
        "connections": "SELECT COUNT(*) FROM connections",
        "performance_rows": "SELECT COUNT(*) FROM performance",
        "audit_rows": "SELECT COUNT(*) FROM audit",
    }
    out = {k: int(db.execute(v).fetchone()[0]) for k, v in q.items()}
    db.close()
    return out


def main() -> int:  # noqa: PLR0915 (one linear scenario, one report)
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--out", type=Path, default=ROOT / "research/experiments/capacity_results.json")
    a = ap.parse_args()
    q = a.quick
    n_reg, n_active, n_dash = (300, 100, 50) if q else (5000, 1000, 500)
    poll_s, sat_s, history_min = (5.0, 3.0, 30) if q else (60.0, 20.0, 1440)
    rng = random.Random(20261024)  # noqa: S311 (reproducible draw of duplicates)
    procs = 3  # client processes (the server has its own)
    report: dict[str, Any] = {
        "profile": "quick" if q else "full",
        "machine": {
            "cpus": os.cpu_count(),
            "mem_gb": round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**30, 1),
            "python": sys.version.split()[0],
            "sqlite": sqlite3.sqlite_version,
            "note": "development container, clients on the same machine as the server",
        },
    }
    work = Path(tempfile.mkdtemp(prefix="dq-load-"))
    data, keyring = work / "data", work / "keys" / "keyring.json"
    pool = cf.ProcessPoolExecutor(procs + 1, mp_context=mp.get_context("spawn"))  # +1: the flooder

    emails, report["P0_registration"] = register(data, keyring, n_reg)
    print("P0", report["P0_registration"], flush=True)
    server = Server(data, keyring)
    report["server_cold_start_s"] = round(server.start(), 2)

    # P1 activation
    chosen = emails[:n_active]
    users = [(e, f"10.{i // 250}.{i % 250}.{1 + i % 7}") for i, e in enumerate(chosen)]
    with Sampler(server) as s1:
        acts = [
            r for part in pool.map(activate_users, [server.port] * procs, split(users, procs)) for r in part
        ]
    ok = [u for u in acts if u["subscription_id"] and u["account_id"]]
    p1: dict[str, Any] = {
        "users": len(users),
        "fully_set_up": len(ok),
        "retries_after_503": sum(u["retries_503"] for u in acts),
        **s1.report(),
    }
    for step in ("login", "subscribe", "connect"):
        p1[step] = {
            **latency([u["lat"][step][1] for u in acts]),
            "statuses": statuses([u["lat"][step][0] for u in acts]),
        }
    now_s = int(time.time())
    chains = [
        [
            link_event(u["subscription_id"], f"sub_{i}"),
            paid_event(f"sub_{i}", f"evt_p0_{i}", now_s, now_s + 30 * DAY_S),
        ]
        for i, u in enumerate(ok)
    ]
    chains = with_duplicates(chains, 0.2, rng)
    sent = sum(len(c) for c in chains)
    with Sampler(server) as s2:
        hooks = [
            r
            for part in pool.map(send_webhooks, [server.port] * procs, split(chains, procs), [17] * procs)
            for r in part
        ]
    p1["webhooks"] = {
        "deliveries": sent,
        "unique_events": len({h[0] for h in hooks}),
        "outcomes": statuses([h[2] for h in hooks]),
        "http": statuses([h[1] for h in hooks]),
        "per_s": round(sent / s2.wall_s, 1),
        **latency([h[3] for h in hooks]),
        **s2.report(),
    }
    report["P1_activation"] = p1
    print("P1", json.dumps(p1)[:400], flush=True)
    server.stop()

    # history recorded while the server is down (the writer is the same SQLite file in production)
    db = sqlite3.connect(data / "platform.db")
    pairs = [
        (str(t), str(a))
        for t, a in db.execute("SELECT tenant_id, account_id FROM connections ORDER BY account_id").fetchall()
    ]
    db.close()
    report["history"] = record_history(data, keyring, pairs, history_min)
    print("history", report["history"], flush=True)
    server.start()

    dash = [(u["cookie"], u["ip"]) for u in ok[:n_dash]]

    def polled(name: str, duration: float, think: float) -> None:
        start_at = time.time() + 3
        futs = pool.map(
            poll_users,
            [server.port] * procs,
            split(dash, procs),
            [start_at] * procs,
            [duration] * procs,
            [think] * procs,
        )
        with Sampler(server, start_at) as smp:
            polls = [r for part in futs for r in part]
        report[name] = {
            "users": len(dash),
            "think_s": think,
            "duration_s": duration,
            "requests": len(polls),
            "per_s": round(sum(1 for p in polls if p[2] == 200) / duration, 1),
            "statuses": statuses([p[2] for p in polls]),
            **latency([p[1] for p in polls]),
            **smp.report(),
        }
        print(name, report[name], flush=True)

    polled("P2_dashboard_2s", poll_s, 2.0)
    polled("P3_saturation", sat_s, 0.0)

    # P4 peak: dashboard + renewal burst + one tenant flooding
    flooder, rest = dash[0], dash[1:]
    renew = with_duplicates(
        [
            [paid_event(f"sub_{i}", f"evt_p1_{i}", now_s + 30 * DAY_S, now_s + 60 * DAY_S)]
            for i in range(len(ok))
        ],
        0.2,
        rng,
    )
    start_at = time.time() + 3
    f_poll = pool.map(
        poll_users,
        [server.port] * procs,
        split(rest, procs),
        [start_at] * procs,
        [poll_s] * procs,
        [2.0] * procs,
    )
    f_flood = pool.submit(flood_tenant, server.port, flooder[0], flooder[1], start_at, poll_s, 20)
    with Sampler(server, start_at) as s5:
        time.sleep(max(0.0, start_at + poll_s / 3 - time.time()))
        burst_t0 = time.perf_counter()
        burst = send_webhooks(server.port, renew, 100)
        burst_s = time.perf_counter() - burst_t0
        polls = [r for part in f_poll for r in part]
        flood = f_flood.result()
    report["P4_peak"] = {
        "dashboard": {
            "users": len(rest),
            "statuses": statuses([p[2] for p in polls]),
            **latency([p[1] for p in polls]),
        },
        "webhook_burst": {
            "deliveries": len(burst),
            "unique_events": len({h[0] for h in burst}),
            "outcomes": statuses([h[2] for h in burst]),
            "http": statuses([h[1] for h in burst]),
            "wall_s": round(burst_s, 2),
            "per_s": round(len(burst) / burst_s, 1),
            **latency([h[3] for h in burst]),
        },
        "flooding_tenant_20_threads": flood,
        **s5.report(),
    }
    print("P4", json.dumps(report["P4_peak"])[:600], flush=True)
    report["server_limits"] = server.stats()

    # P5 crash recovery
    before = count_state(data)
    server.kill()
    report["P5_crash"] = {
        "state_before_kill": before,
        "restart_to_first_answer_s": round(server.start(), 2),
        "state_after_restart": count_state(data),
        "server_open_s": round(server.stats()["open_s"], 2),
        "audit_rows_verified": server.stats()["audit_rows"],
        "audit_verify_s": round(server.stats()["audit_verify_s"], 2),
    }
    report["P5_crash"]["state_kept"] = (
        report["P5_crash"]["state_before_kill"] == report["P5_crash"]["state_after_restart"]
    )
    print("P5", report["P5_crash"], flush=True)
    server.stop()

    report["P6_account_checks"] = check_accounts(data, keyring)
    print("P6", report["P6_account_checks"], flush=True)
    sizes = {p.name: p.stat().st_size for p in data.rglob("*") if p.is_file()}
    report["disk_mb"] = round(sum(sizes.values()) / 2**20, 1)
    expected_events = 2 * len(ok) + len(ok)  # link + first invoice + renewal, once each
    report["events_lost"] = expected_events - count_state(data)["payment_events"]
    pool.shutdown()
    shutil.rmtree(work)  # synthetic accounts only, but hundreds of MB
    a.out.write_text(json.dumps(report, indent=1, sort_keys=True) + "\n")
    print("written", a.out)
    return 0


if __name__ == "__main__":
    if len(sys.argv) == 5 and sys.argv[1] == "--serve":
        sys.exit(serve_main(Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4])))
    sys.exit(main())
