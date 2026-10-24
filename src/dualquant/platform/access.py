"""From commercial state to one execution authorization (spec §17.1-17.4, §0.3 LIVE gates).

:meth:`LiveAccess.authorization` combines the subscription rights, the plan version in force, the
API connection and the three capitals into an :class:`AccountAuthorization` for exactly one
account, plus the list of reasons that block new LIVE exposure. A worker gets a vault grant only
for that account and only while nothing blocks it. When rights are lost the authorization turns
``subscription_active`` off, which the router treats as reduce-only: exits and reductions still
pass, new exposure is refused.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal

from dualquant.common.errors import SecurityError
from dualquant.live.modes import Environment
from dualquant.live.router import AccountAuthorization
from dualquant.platform.billing import BillingService
from dualquant.platform.connections import ConnStatus
from dualquant.platform.db import PlatformDB
from dualquant.platform.identity import IdentityService, Permission, Principal
from dualquant.platform.plans import BillingPolicy, Capital, CatalogStore
from dualquant.platform.vault import ServiceGrant

WORKER = "execution-worker"


@dataclass(frozen=True, slots=True)
class AccessDecision:
    authorization: AccountAuthorization
    blockers: tuple[str, ...]

    @property
    def live_allowed(self) -> bool:
        return not self.blockers


def _dec(v: object) -> Decimal | None:
    return None if v is None else Decimal(str(v))


class LiveAccess:
    def __init__(
        self,
        db: PlatformDB,
        identity: IdentityService,
        billing: BillingService,
        catalogs: CatalogStore,
        policy: BillingPolicy,
        *,
        clock_ns: Callable[[], int] = time.time_ns,
    ) -> None:
        self.db, self.identity, self.billing, self.catalogs, self.policy = (
            db,
            identity,
            billing,
            catalogs,
            policy,
        )
        self._clock_ns = clock_ns

    # capital -----------------------------------------------------------------------------------

    def _upsert_capital(
        self,
        tenant_id: str,
        account_id: str,
        *,
        column: str,
        value: str | None,
        actor: str,
        extra: dict[str, int] | None = None,
    ) -> None:
        if (
            self.db.one(
                "SELECT 1 FROM connections WHERE tenant_id = ? AND account_id = ?", (tenant_id, account_id)
            )
            is None
        ):
            raise SecurityError("CONNECTION_UNKNOWN", "no such connection for this tenant")
        now = self._clock_ns()
        extra = extra or {}
        cols = [column, *extra]
        with self.db.tx() as c:
            c.execute(
                "INSERT OR IGNORE INTO capital (tenant_id, account_id, updated_ns) VALUES (?, ?, ?)",
                (tenant_id, account_id, now),
            )
            sets = ", ".join(f"{k} = ?" for k in (*cols, "updated_ns"))
            c.execute(
                f"UPDATE capital SET {sets} WHERE tenant_id = ? AND account_id = ?",  # noqa: S608
                (value, *extra.values(), now, tenant_id, account_id),
            )
            self.db.audit(
                c,
                at_ns=now,
                actor=actor,
                tenant_id=tenant_id,
                action=f"CAPITAL_{column.upper()}",
                target=account_id,
                detail={"value": value},
            )

    def declare_capital(self, principal: Principal, account_id: str, usd: Decimal) -> None:
        self.identity.authorize(
            principal, Permission.MANAGE_OWN_CONNECTIONS, principal.tenant_id, action="CAPITAL_DECLARE"
        )
        if usd < 0:
            raise SecurityError("CAPITAL_NEGATIVE", "declared capital must be >= 0")
        self._upsert_capital(
            principal.tenant_id, account_id, column="declared_usd", value=str(usd), actor=principal.actor
        )

    def allocate_capital(self, principal: Principal, account_id: str, usd: Decimal) -> None:
        """What the bot may use. Raising it never raises leverage or per-trade risk by itself."""
        self.identity.authorize(
            principal, Permission.MANAGE_OWN_CONNECTIONS, principal.tenant_id, action="CAPITAL_ALLOCATE"
        )
        if usd < 0:
            raise SecurityError("CAPITAL_NEGATIVE", "allocated capital must be >= 0")
        self._upsert_capital(
            principal.tenant_id, account_id, column="allocated_usd", value=str(usd), actor=principal.actor
        )

    def record_verified_equity(self, tenant_id: str, account_id: str, usd: Decimal, at_ns: int) -> None:
        """Equity read from the venue by the worker (e.g. ``OkxExecution.total_equity_usd``)."""
        self._upsert_capital(
            tenant_id,
            account_id,
            column="verified_equity_usd",
            value=str(usd),
            actor=f"service:{WORKER}",
            extra={"verified_ns": at_ns},
        )

    def capital(self, tenant_id: str, account_id: str) -> Capital:
        row = self.db.one(
            "SELECT * FROM capital WHERE tenant_id = ? AND account_id = ?", (tenant_id, account_id)
        )
        if row is None:
            return Capital(None, None, None, None)
        return Capital(
            _dec(row["declared_usd"]),
            _dec(row["verified_equity_usd"]),
            row["verified_ns"],
            _dec(row["allocated_usd"]),
        )

    # the decision ------------------------------------------------------------------------------

    def decide(self, tenant_id: str, account_id: str, now_ns: int | None = None) -> AccessDecision:
        now = self._clock_ns() if now_ns is None else now_ns
        conn = self.db.one(
            "SELECT * FROM connections WHERE tenant_id = ? AND account_id = ?", (tenant_id, account_id)
        )
        if conn is None:
            raise SecurityError("CONNECTION_UNKNOWN", "no such connection for this tenant")
        tenant = self.db.one("SELECT status FROM tenants WHERE tenant_id = ?", (tenant_id,))
        rights = self.billing.rights(tenant_id, now)
        blockers: list[str] = []
        if tenant is None or tenant["status"] != "ACTIVE":
            blockers.append("tenant disabled")
        if not rights.live_new_exposure:
            blockers.append(rights.warning or f"subscription {rights.status}")
        instruments: frozenset[str] = frozenset()
        if rights.plan_id is not None and rights.catalog_version is not None:
            plan = self.catalogs.get(rights.catalog_version).plan(rights.plan_id)
            if not plan.live_allowed:
                blockers.append(f"plan {plan.plan_id} has no LIVE right")
            if conn["exchange"] not in plan.venues:
                blockers.append(f"plan {plan.plan_id} does not include {conn['exchange']}")
            instruments = frozenset(plan.instruments)
            blockers += self.capital(tenant_id, account_id).live_blockers(plan, self.policy, now)
        env = Environment(conn["environment"])
        if conn["status"] != ConnStatus.CONNECTED_TRADING:
            blockers.append(f"API connection {conn['status']}")
        last = conn["last_check_ns"]
        if last is None or now - int(last) > self.policy.capital_verification_max_age_hours * 3600 * 10**9:
            blockers.append("API connection not checked recently")
        consent = conn["production_consent_ns"]
        if env is Environment.PRODUCTION:
            if consent is None:
                blockers.append("no real-money consent")
            if not conn["ip_restricted"]:
                blockers.append("production key is not restricted to the server IP")
        auth = AccountAuthorization(
            tenant_id=tenant_id,
            account_id=account_id,
            venue=str(conn["exchange"]),
            environments=frozenset({env}) if conn["status"] == ConnStatus.CONNECTED_TRADING else frozenset(),
            subscription_active=not blockers,
            instruments=instruments,
            production_consent_ns=consent,
        )
        return AccessDecision(auth, tuple(blockers))

    def worker_grant(self, tenant_id: str, account_id: str, *, reduce_only: bool = False) -> ServiceGrant:
        """A vault grant for one account. Reduce-only work (exits) is allowed while blocked."""
        decision = self.decide(tenant_id, account_id)
        conn = self.db.one("SELECT status FROM connections WHERE account_id = ?", (account_id,))
        if conn is None or conn["status"] in (ConnStatus.REVOKED, ConnStatus.EXPIRED):
            raise SecurityError("CONNECTION_REVOKED", "revoked: no grant")
        if decision.blockers and not reduce_only:
            raise SecurityError("LIVE_BLOCKED", "; ".join(decision.blockers))
        return ServiceGrant(WORKER, tenant_id, account_id)
