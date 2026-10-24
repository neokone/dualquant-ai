"""Subscriber API connections (spec §17.4): consent, vault, minimal permissions, checks, revocation.

The secret goes straight into the vault; this module keeps only the reference and non-secret facts
(venue uid, permissions, IP restriction, last check, last error code). A key that can withdraw or
transfer funds is never used (``PERMISSION_MISMATCH``). Checks call documented read endpoints only;
no order is ever sent to "test" a key. Revocation destroys the secret and tells every listener
(the execution workers) at once, so new submissions stop immediately.
"""

from __future__ import annotations

import json
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from typing import Any, Protocol

from dualquant.common.errors import BillingError, DualQuantError, SecurityError
from dualquant.live.modes import Environment
from dualquant.live.okx import OkxCredentials, OkxExecution, Transport, urllib_transport
from dualquant.live.venue import VenueError, VenueErrorKind
from dualquant.platform.billing import BillingService
from dualquant.platform.db import PlatformDB
from dualquant.platform.identity import IdentityService, Permission, Principal
from dualquant.platform.plans import CatalogStore
from dualquant.platform.vault import SecretValue, SecretVault, ServiceGrant

VALIDATOR = "connection-validator"
EXCHANGES = frozenset({"OKX"})


class ConnStatus(StrEnum):
    NOT_CONNECTED = "NOT_CONNECTED"
    PENDING_VALIDATION = "PENDING_VALIDATION"
    CONNECTED_READ_ONLY = "CONNECTED_READ_ONLY"
    CONNECTED_TRADING = "CONNECTED_TRADING"
    PERMISSION_MISMATCH = "PERMISSION_MISMATCH"
    EXPIRED = "EXPIRED"
    REVOKED = "REVOKED"
    DEGRADED = "DEGRADED"
    ERROR = "ERROR"


@dataclass(frozen=True, slots=True)
class ProbeResult:
    venue_uid: str
    permissions: frozenset[str]  # normalized: READ, TRADE, WITHDRAW
    ip_restricted: bool
    account_mode: str
    equity_usd: Decimal | None = None  # VERIFIED_ACCOUNT_EQUITY when the key can read the balance


class Probe(Protocol):
    def __call__(
        self, exchange: str, environment: Environment, credentials: dict[str, SecretValue]
    ) -> ProbeResult: ...


def okx_probe(transport: Transport = urllib_transport) -> Probe:
    """Read ``/api/v5/account/config`` with the subscriber's key (demo header on TESTNET)."""

    def probe(exchange: str, environment: Environment, credentials: dict[str, SecretValue]) -> ProbeResult:
        creds = OkxCredentials(
            credentials["api_key"].reveal(),
            credentials["secret"].reveal(),
            credentials["passphrase"].reveal(),
        )
        okx = OkxExecution(environment, creds, transport=transport)
        cfg = okx.account_config()
        names = {"read_only": "READ", "trade": "TRADE", "withdraw": "WITHDRAW"}
        perms = frozenset(
            names.get(p.strip(), p.strip().upper()) for p in cfg["perm"].split(",") if p.strip()
        )
        mode = f"acctLv={cfg['acctLv']},posMode={cfg['posMode']}"
        equity = None if "WITHDRAW" in perms else okx.total_equity_usd()  # never use a withdrawal key
        return ProbeResult(cfg["uid"], perms, bool(cfg["ip"].strip()), mode, equity)

    return probe


REQUIRED_FIELDS = {"OKX": ("api_key", "secret", "passphrase")}


class ConnectionService:
    def __init__(
        self,
        db: PlatformDB,
        vault: SecretVault,
        identity: IdentityService,
        billing: BillingService,
        catalogs: CatalogStore,
        *,
        clock_ns: Callable[[], int] = time.time_ns,
    ) -> None:
        self.db, self.vault, self.identity, self.billing, self.catalogs = (
            db,
            vault,
            identity,
            billing,
            catalogs,
        )
        self._clock_ns = clock_ns
        self._revocation_listeners: list[Callable[[str, str, int], None]] = []
        self._equity_listeners: list[Callable[[str, str, Decimal, int], None]] = []

    def on_revocation(self, listener: Callable[[str, str, int], None]) -> None:
        """``listener(tenant_id, account_id, at_ns)`` runs inside :meth:`revoke` before it returns."""
        self._revocation_listeners.append(listener)

    def on_equity(self, listener: Callable[[str, str, Decimal, int], None]) -> None:
        """``listener(tenant_id, account_id, equity_usd, at_ns)`` after a check that read the balance."""
        self._equity_listeners.append(listener)

    def _row(self, tenant_id: str, account_id: str) -> Any:
        row = self.db.one(
            "SELECT * FROM connections WHERE account_id = ? AND tenant_id = ?", (account_id, tenant_id)
        )
        if row is None:
            raise SecurityError("CONNECTION_UNKNOWN", "no such connection for this tenant")
        return row

    def connect(
        self,
        principal: Principal,
        exchange: str,
        environment: Environment,
        label: str,
        credentials: dict[str, SecretValue],
        *,
        consent: bool,
    ) -> str:
        """Store a new key (sealed) for the principal's own tenant. Usable only after validation."""
        tid = principal.tenant_id
        self.identity.authorize(principal, Permission.MANAGE_OWN_CONNECTIONS, tid, action="API_CONNECT")
        if not consent:
            raise SecurityError("CONSENT_REQUIRED", "the subscriber must consent to connecting the account")
        if exchange not in EXCHANGES:
            raise SecurityError("EXCHANGE_UNSUPPORTED", exchange)
        if environment is Environment.NONE:
            raise SecurityError(
                "ENVIRONMENT_INVALID", "a connection is for a testnet or a production account"
            )
        fields = REQUIRED_FIELDS[exchange]
        if set(credentials) != set(fields) or not all(
            isinstance(v, SecretValue) for v in credentials.values()
        ):
            raise SecurityError("CREDENTIALS_SHAPE", f"{exchange} needs exactly {', '.join(fields)}")
        sub = self.billing.current(tid)
        if sub is None:
            raise BillingError("SUBSCRIPTION_MISSING", "subscribe to a plan before connecting an account")
        plan = self.catalogs.get(int(sub["catalog_version"])).plan(sub["plan_id"])
        if exchange not in plan.venues:
            raise BillingError("PLAN_VENUE", f"plan {plan.plan_id} does not include {exchange}")
        live = self.db.one(
            "SELECT COUNT(*) AS n FROM connections WHERE tenant_id = ? AND status NOT IN"
            " ('REVOKED','EXPIRED')",
            (tid,),
        )
        if live is not None and int(live["n"]) >= plan.max_api_connections:
            raise BillingError("PLAN_CONNECTIONS", f"plan {plan.plan_id} allows {plan.max_api_connections}")
        now = self._clock_ns()
        account_id = f"acc_{secrets.token_hex(8)}"
        blob = SecretValue(json.dumps({k: credentials[k].reveal() for k in fields}))
        ref = self.vault.seal(tid, account_id, f"{exchange}:api", blob, service=VALIDATOR)
        with self.db.tx() as c:
            c.execute(
                "INSERT INTO connections (account_id, tenant_id, exchange, environment, label, status,"
                " secret_ref,"
                " consent_ns, created_ns) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    account_id,
                    tid,
                    exchange,
                    environment.value,
                    label[:64],
                    ConnStatus.PENDING_VALIDATION,
                    ref,
                    now,
                    now,
                ),
            )
            self.db.audit(
                c,
                at_ns=now,
                actor=principal.actor,
                tenant_id=tid,
                action="API_CONNECTED",
                target=account_id,
                detail={"exchange": exchange, "environment": environment.value},
            )
        return account_id

    def validate(self, tenant_id: str, account_id: str, probe: Probe) -> ConnStatus:
        """Check the key against the venue with a read endpoint and record the verdict."""
        row = self._row(tenant_id, account_id)
        if row["status"] in (ConnStatus.REVOKED, ConnStatus.EXPIRED):
            raise SecurityError("CONNECTION_REVOKED", "a revoked connection cannot be validated")
        now = self._clock_ns()
        env = Environment(row["environment"])
        fields: dict[str, Any] = {"last_check_ns": now}
        try:
            raw = self.vault.open(str(row["secret_ref"]), ServiceGrant(VALIDATOR, tenant_id, account_id))
            creds = {k: SecretValue(v) for k, v in json.loads(raw.reveal()).items()}
            res = probe(str(row["exchange"]), env, creds)
        except VenueError as exc:  # message may echo request data: keep the code only
            status = ConnStatus.ERROR if exc.kind is VenueErrorKind.AUTH else ConnStatus.DEGRADED
            fields["last_error"] = f"{exc.kind}:{exc.venue_code}"
        except DualQuantError as exc:
            status, fields["last_error"] = ConnStatus.ERROR, exc.code
        else:
            fields |= {
                "venue_uid": res.venue_uid,
                "scopes": ",".join(sorted(res.permissions)),
                "ip_restricted": int(res.ip_restricted),
                "account_mode": res.account_mode,
                "last_error": None,
            }
            if "WITHDRAW" in res.permissions:
                status, fields["last_error"] = (
                    ConnStatus.PERMISSION_MISMATCH,
                    "key can withdraw: create one without",
                )
            elif "TRADE" in res.permissions:
                status = ConnStatus.CONNECTED_TRADING
            elif "READ" in res.permissions:
                status = ConnStatus.CONNECTED_READ_ONLY
            else:
                status, fields["last_error"] = ConnStatus.PERMISSION_MISMATCH, "key has no read permission"
        sets = ", ".join(f"{k} = ?" for k in ("status", *fields))
        with self.db.tx() as c:
            c.execute(
                f"UPDATE connections SET {sets} WHERE account_id = ?",  # noqa: S608 (fixed column names)
                (status, *fields.values(), account_id),
            )
            self.db.audit(
                c,
                at_ns=now,
                actor=f"service:{VALIDATOR}",
                tenant_id=tenant_id,
                action="API_VALIDATED",
                target=account_id,
                detail={"status": status, "error": fields.get("last_error")},
            )
        if (
            status in (ConnStatus.CONNECTED_TRADING, ConnStatus.CONNECTED_READ_ONLY)
            and res.equity_usd is not None
        ):
            for listener in self._equity_listeners:
                listener(tenant_id, account_id, res.equity_usd, now)
        return status

    def consent_production(self, principal: Principal, account_id: str) -> None:
        """The subscriber's explicit consent to real-money trading on this account (needs 2FA)."""
        tid = principal.tenant_id
        self.identity.authorize(principal, Permission.MANAGE_OWN_CONNECTIONS, tid, action="LIVE_CONSENT")
        if principal.strong_auth_ns is None:
            raise SecurityError("TOTP_REQUIRED", "real-money consent needs the second factor")
        row = self._row(tid, account_id)
        if row["environment"] != Environment.PRODUCTION.value:
            raise SecurityError("CONSENT_ENVIRONMENT", "consent applies to production accounts only")
        now = self._clock_ns()
        with self.db.tx() as c:
            c.execute(
                "UPDATE connections SET production_consent_ns = ? WHERE account_id = ?", (now, account_id)
            )
            self.db.audit(
                c, at_ns=now, actor=principal.actor, tenant_id=tid, action="LIVE_CONSENT", target=account_id
            )

    def revoke(self, principal: Principal, account_id: str, *, tenant_id: str | None = None) -> None:
        """Subscriber revokes their own key, or a risk operator revokes any (audited)."""
        tid = tenant_id or principal.tenant_id
        perm = Permission.MANAGE_OWN_CONNECTIONS if tid == principal.tenant_id else Permission.RISK_CONTROL
        self.identity.authorize(principal, perm, tid, action="API_REVOKE")
        row = self._row(tid, account_id)
        now = self._clock_ns()
        with self.db.tx() as c:
            c.execute(
                "UPDATE connections SET status = ?, revoked_ns = ?, secret_ref = NULL,"
                " production_consent_ns = NULL"
                " WHERE account_id = ?",
                (ConnStatus.REVOKED, now, account_id),
            )
            self.db.audit(
                c, at_ns=now, actor=principal.actor, tenant_id=tid, action="API_REVOKED", target=account_id
            )
        if row["secret_ref"]:
            self.vault.destroy(str(row["secret_ref"]), service=VALIDATOR)
        for listener in self._revocation_listeners:
            listener(tid, account_id, now)

    def view(self, principal: Principal, tenant_id: str) -> list[dict[str, Any]]:
        """Non-secret facts for a dashboard (spec §17.1: never keys, secrets, signatures)."""
        perm = Permission.VIEW_OWN if tenant_id == principal.tenant_id else Permission.VIEW_TENANT_STATUS
        self.identity.authorize(principal, perm, tenant_id, action="API_VIEW")
        cols = (
            "account_id, exchange, environment, label, status, venue_uid, scopes, ip_restricted,"
            " account_mode,"
            " last_check_ns, last_error, consent_ns, production_consent_ns, revoked_ns"
        )
        rows = self.db.query(
            f"SELECT {cols} FROM connections WHERE tenant_id = ? ORDER BY created_ns",  # noqa: S608 (constant)
            (tenant_id,),
        )
        return [dict(r) for r in rows]
