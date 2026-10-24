"""Business database of the platform (SQLite, WAL) and its hash-chained audit trail.

Every tenant-owned row carries ``tenant_id``; services filter on the tenant of the authenticated
principal, never on an identifier sent by a client (spec §17.1). Secrets are not stored here: the
vault keeps them in a separate file under separate keys, and this database only holds references.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from dualquant.common.errors import StorageError

SCHEMA_VERSION = 1
GENESIS = "0" * 64

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS tenants (
    tenant_id TEXT PRIMARY KEY, name TEXT NOT NULL, status TEXT NOT NULL, created_ns INTEGER NOT NULL,
    disabled_ns INTEGER, disabled_reason TEXT
);
CREATE TABLE IF NOT EXISTS users (
    user_id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES tenants(tenant_id),
    email TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL, totp_ref TEXT, totp_last_step INTEGER,
    status TEXT NOT NULL, failed_logins INTEGER NOT NULL DEFAULT 0, locked_until_ns INTEGER,
    created_ns INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS roles (
    user_id TEXT NOT NULL REFERENCES users(user_id), role TEXT NOT NULL, granted_ns INTEGER NOT NULL,
    granted_by TEXT NOT NULL, PRIMARY KEY (user_id, role)
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(user_id),
    tenant_id TEXT NOT NULL, created_ns INTEGER NOT NULL, expires_ns INTEGER NOT NULL,
    strong_auth_ns INTEGER, revoked_ns INTEGER
);
CREATE TABLE IF NOT EXISTS plan_catalogs (
    version INTEGER PRIMARY KEY, sha256 TEXT NOT NULL, body TEXT NOT NULL, loaded_ns INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS subscriptions (
    subscription_id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES tenants(tenant_id),
    plan_id TEXT NOT NULL, catalog_version INTEGER NOT NULL, status TEXT NOT NULL,
    period_start_ns INTEGER, period_end_ns INTEGER, past_due_since_ns INTEGER, grace_until_ns INTEGER,
    provider TEXT, provider_customer_id TEXT, provider_subscription_id TEXT UNIQUE,
    last_provider_event_ns INTEGER NOT NULL DEFAULT 0, created_ns INTEGER NOT NULL,
    updated_ns INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS subscription_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT, subscription_id TEXT NOT NULL, tenant_id TEXT NOT NULL,
    from_status TEXT, to_status TEXT NOT NULL, plan_id TEXT NOT NULL, catalog_version INTEGER NOT NULL,
    at_ns INTEGER NOT NULL, reason TEXT NOT NULL, event_id TEXT
);
CREATE TABLE IF NOT EXISTS payment_events (
    event_id TEXT PRIMARY KEY, provider TEXT NOT NULL, type TEXT NOT NULL, created_ns INTEGER NOT NULL,
    received_ns INTEGER NOT NULL, tenant_id TEXT, subscription_id TEXT, outcome TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS invoices (
    invoice_id TEXT PRIMARY KEY, provider TEXT NOT NULL, tenant_id TEXT NOT NULL,
    subscription_id TEXT NOT NULL, amount_minor INTEGER NOT NULL, currency TEXT NOT NULL,
    status TEXT NOT NULL, period_start_ns INTEGER, period_end_ns INTEGER, updated_ns INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS capital (
    tenant_id TEXT NOT NULL, account_id TEXT NOT NULL, declared_usd TEXT, verified_equity_usd TEXT,
    verified_ns INTEGER, allocated_usd TEXT, updated_ns INTEGER NOT NULL,
    PRIMARY KEY (tenant_id, account_id)
);
CREATE TABLE IF NOT EXISTS connections (
    account_id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES tenants(tenant_id),
    exchange TEXT NOT NULL, environment TEXT NOT NULL, label TEXT NOT NULL, status TEXT NOT NULL,
    secret_ref TEXT, venue_uid TEXT, scopes TEXT NOT NULL DEFAULT '', ip_restricted INTEGER,
    account_mode TEXT, consent_ns INTEGER NOT NULL, production_consent_ns INTEGER, last_check_ns INTEGER,
    last_error TEXT, revoked_ns INTEGER, created_ns INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS alerts (
    alert_id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, account_id TEXT, mode TEXT NOT NULL,
    severity TEXT NOT NULL, kind TEXT NOT NULL, order_state TEXT, title TEXT NOT NULL,
    body TEXT NOT NULL, at_ns INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS performance (
    tenant_id TEXT NOT NULL, account_id TEXT NOT NULL, engine TEXT NOT NULL, mode TEXT NOT NULL,
    at_ns INTEGER NOT NULL, realized_usd TEXT NOT NULL, unrealized_usd TEXT NOT NULL, fees_usd TEXT NOT NULL,
    funding_usd TEXT NOT NULL, equity_usd TEXT NOT NULL, exposure_usd TEXT NOT NULL,
    margin_used_usd TEXT NOT NULL,
    orders INTEGER NOT NULL, fills INTEGER NOT NULL, rejects INTEGER NOT NULL,
    PRIMARY KEY (tenant_id, account_id, engine, mode, at_ns)
);
CREATE TABLE IF NOT EXISTS performance_stats (
    tenant_id TEXT NOT NULL, account_id TEXT NOT NULL, engine TEXT NOT NULL, mode TEXT NOT NULL,
    first_at_ns INTEGER NOT NULL, last_at_ns INTEGER NOT NULL, peak_equity_usd TEXT NOT NULL,
    max_drawdown_usd TEXT NOT NULL, PRIMARY KEY (tenant_id, account_id, engine, mode)
);
CREATE TABLE IF NOT EXISTS audit (
    seq INTEGER PRIMARY KEY, at_ns INTEGER NOT NULL, actor TEXT NOT NULL, tenant_id TEXT,
    action TEXT NOT NULL, target TEXT NOT NULL, detail TEXT NOT NULL, prev TEXT NOT NULL,
    hash TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS users_tenant ON users(tenant_id);
CREATE INDEX IF NOT EXISTS subs_tenant ON subscriptions(tenant_id);
CREATE INDEX IF NOT EXISTS conns_tenant ON connections(tenant_id);
CREATE INDEX IF NOT EXISTS alerts_tenant ON alerts(tenant_id, at_ns);
CREATE INDEX IF NOT EXISTS audit_tenant ON audit(tenant_id, seq);
CREATE INDEX IF NOT EXISTS history_sub ON subscription_history(subscription_id, id);
"""


def _audit_hash(prev: str, row: dict[str, Any]) -> str:
    body = json.dumps(row, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256((prev + body).encode()).hexdigest()


class PlatformDB:
    """One SQLite file, one connection guarded by a lock (writes are serialized by SQLite anyway)."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path) if str(path) != ":memory:" else None
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None, timeout=30.0)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self._lock:
            self._conn.execute("PRAGMA foreign_keys = ON")
            if self.path is not None:
                self._conn.execute("PRAGMA journal_mode = WAL")
                self._conn.execute("PRAGMA synchronous = FULL")
            self._conn.executescript(SCHEMA)
            row = self._conn.execute("SELECT value FROM meta WHERE key = 'schema'").fetchone()
            if row is None:
                self._conn.execute(
                    "INSERT INTO meta (key, value) VALUES ('schema', ?)", (str(SCHEMA_VERSION),)
                )
            elif int(row["value"]) != SCHEMA_VERSION:
                raise StorageError(
                    "PLATFORM_SCHEMA", f"database schema {row['value']}, code expects {SCHEMA_VERSION}"
                )

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        """A write transaction: everything inside commits together or not at all."""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self._conn
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            self._conn.execute("COMMIT")

    def query(self, sql: str, params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
        with self._lock:
            return list(self._conn.execute(sql, params).fetchall())

    def one(self, sql: str, params: tuple[Any, ...] = ()) -> sqlite3.Row | None:
        with self._lock:
            row: sqlite3.Row | None = self._conn.execute(sql, params).fetchone()
            return row

    # audit -------------------------------------------------------------------------------------

    def audit(
        self,
        conn: sqlite3.Connection,
        *,
        at_ns: int,
        actor: str,
        tenant_id: str | None,
        action: str,
        target: str,
        detail: dict[str, Any] | None = None,
    ) -> int:
        """Append one audit row inside the caller's transaction. ``detail`` must hold no secret."""
        last = conn.execute("SELECT seq, hash FROM audit ORDER BY seq DESC LIMIT 1").fetchone()
        seq, prev = (1, GENESIS) if last is None else (int(last["seq"]) + 1, str(last["hash"]))
        row = {
            "seq": seq,
            "at_ns": at_ns,
            "actor": actor,
            "tenant_id": tenant_id,
            "action": action,
            "target": target,
            "detail": json.dumps(detail or {}, sort_keys=True, separators=(",", ":")),
        }
        digest = _audit_hash(prev, row)
        conn.execute(
            "INSERT INTO audit (seq, at_ns, actor, tenant_id, action, target, detail, prev, hash)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (seq, at_ns, actor, tenant_id, action, target, row["detail"], prev, digest),
        )
        return seq

    def verify_audit(self) -> int:
        """Re-hash the whole trail; raises on any edited, removed or reordered row."""
        prev = GENESIS
        n = 0
        for r in self.query("SELECT * FROM audit ORDER BY seq"):
            n += 1
            if int(r["seq"]) != n or r["prev"] != prev:
                raise StorageError("AUDIT_BROKEN", f"audit chain broken at seq {r['seq']}")
            row = {k: r[k] for k in ("seq", "at_ns", "actor", "tenant_id", "action", "target", "detail")}
            if _audit_hash(prev, row) != r["hash"]:
                raise StorageError("AUDIT_BROKEN", f"audit row {r['seq']} was modified")
            prev = str(r["hash"])
        return n
