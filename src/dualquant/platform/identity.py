"""Identity, tenants, roles and server-side access control (spec §17.1, deliverable 21).

A request is served for a :class:`Principal` that comes from a session token, never from a tenant
identifier sent by the client. :func:`authorize` is the single gate: a subscriber reaches only
their own tenant; staff roles reach other tenants only through a cross-tenant permission, and every
such access is written to the audit trail. Privileged permissions additionally need a recent
second factor (RFC 6238 TOTP).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
import struct
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

from dualquant.common.errors import SecurityError
from dualquant.platform.db import PlatformDB
from dualquant.platform.vault import SecretValue, SecretVault, ServiceGrant

PLATFORM_TENANT = "platform"
SESSION_TTL_NS = 12 * 3600 * 10**9
STRONG_AUTH_TTL_NS = 15 * 60 * 10**9
MAX_FAILED_LOGINS = 5
LOCKOUT_NS = 15 * 60 * 10**9
TOTP_STEP_S = 30
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2**14, 8, 1
IDENTITY_SERVICE = "identity"


class Role(StrEnum):
    SUBSCRIBER = "SUBSCRIBER"
    SUPPORT = "SUPPORT"
    RISK_OPERATOR = "RISK_OPERATOR"
    BILLING_ADMIN = "BILLING_ADMIN"
    TECH_ADMIN = "TECH_ADMIN"
    AUDITOR = "AUDITOR"


STAFF_ROLES = frozenset(Role) - {Role.SUBSCRIBER}


class Permission(StrEnum):
    VIEW_OWN = "VIEW_OWN"  # own dashboard, subscription, connections, performance, alerts
    MANAGE_OWN_CONNECTIONS = "MANAGE_OWN_CONNECTIONS"
    MANAGE_OWN_SUBSCRIPTION = "MANAGE_OWN_SUBSCRIPTION"
    VIEW_TENANT_STATUS = "VIEW_TENANT_STATUS"  # non-secret status of any tenant (support)
    RISK_CONTROL = "RISK_CONTROL"  # pause a tenant, trip a kill switch
    BILLING_MANAGE = "BILLING_MANAGE"  # suspend, reinstate, refund policy decisions
    TECH_MANAGE = "TECH_MANAGE"  # disable tenants, load plan catalogs, rotate vault keys
    AUDIT_READ = "AUDIT_READ"  # read the audit trail of any tenant


ROLE_PERMISSIONS: dict[Role, frozenset[Permission]] = {
    Role.SUBSCRIBER: frozenset(
        {Permission.VIEW_OWN, Permission.MANAGE_OWN_CONNECTIONS, Permission.MANAGE_OWN_SUBSCRIPTION}
    ),
    Role.SUPPORT: frozenset({Permission.VIEW_TENANT_STATUS}),
    Role.RISK_OPERATOR: frozenset({Permission.VIEW_TENANT_STATUS, Permission.RISK_CONTROL}),
    Role.BILLING_ADMIN: frozenset({Permission.VIEW_TENANT_STATUS, Permission.BILLING_MANAGE}),
    Role.TECH_ADMIN: frozenset({Permission.VIEW_TENANT_STATUS, Permission.TECH_MANAGE}),
    Role.AUDITOR: frozenset({Permission.VIEW_TENANT_STATUS, Permission.AUDIT_READ}),
}
OWN_TENANT_ONLY = frozenset(
    {Permission.VIEW_OWN, Permission.MANAGE_OWN_CONNECTIONS, Permission.MANAGE_OWN_SUBSCRIPTION}
)
PRIVILEGED = frozenset(
    {Permission.RISK_CONTROL, Permission.BILLING_MANAGE, Permission.TECH_MANAGE, Permission.AUDIT_READ}
)


@dataclass(frozen=True, slots=True)
class Principal:
    user_id: str
    tenant_id: str
    roles: frozenset[Role]
    session_hash: str
    strong_auth_ns: int | None

    @property
    def actor(self) -> str:
        return f"user:{self.user_id}"

    def permissions(self) -> frozenset[Permission]:
        out: set[Permission] = set()
        for role in self.roles:
            out |= ROLE_PERMISSIONS[role]
        return frozenset(out)


# each scrypt call takes 128 x r x N bytes (16 MiB here): bound the concurrent ones so a login storm
# queues instead of pushing the server's memory to hundreds of MiB
HASH_SLOTS = threading.BoundedSemaphore(max(2, os.cpu_count() or 2))


def _scrypt(password: bytes, salt: bytes, n: int, r: int, p: int) -> bytes:
    with HASH_SLOTS:
        return hashlib.scrypt(password, salt=salt, n=n, r=r, p=p, dklen=32)


def hash_password(password: str) -> str:
    if len(password) < 12:
        raise SecurityError("PASSWORD_WEAK", "a password needs at least 12 characters")
    salt = secrets.token_bytes(16)
    digest = _scrypt(password.encode(), salt, SCRYPT_N, SCRYPT_R, SCRYPT_P)
    b64 = base64.b64encode
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${b64(salt).decode()}${b64(digest).decode()}"


def check_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt, digest = stored.split("$")
    except ValueError:
        return False
    if scheme != "scrypt":
        return False
    got = _scrypt(password.encode(), base64.b64decode(salt), int(n), int(r), int(p))
    return hmac.compare_digest(got, base64.b64decode(digest))


def totp(seed: bytes, step: int, digits: int = 6) -> str:
    """RFC 6238 / RFC 4226 code for time step ``step`` (HMAC-SHA1, dynamic truncation)."""
    mac = hmac.new(seed, struct.pack(">Q", step), hashlib.sha1).digest()
    offset = mac[-1] & 0x0F
    code = (struct.unpack(">I", mac[offset : offset + 4])[0] & 0x7FFFFFFF) % 10**digits
    return f"{code:0{digits}d}"


def session_hash(token: str) -> str:
    """What the database keeps of a session token (and the key of the per-session rate limit)."""
    return hashlib.sha256(token.encode()).hexdigest()


_token_hash = session_hash


class IdentityService:
    def __init__(
        self, db: PlatformDB, vault: SecretVault, *, clock_ns: Callable[[], int] = time.time_ns
    ) -> None:
        self.db, self.vault, self._clock_ns = db, vault, clock_ns
        with db.tx() as c:
            if c.execute("SELECT 1 FROM tenants WHERE tenant_id = ?", (PLATFORM_TENANT,)).fetchone() is None:
                c.execute(
                    "INSERT INTO tenants (tenant_id, name, status, created_ns) VALUES (?, ?, 'ACTIVE', ?)",
                    (PLATFORM_TENANT, "DualQuant staff", self._clock_ns()),
                )

    # tenants and users -------------------------------------------------------------------------

    def create_subscriber(self, email: str, password: str, name: str) -> tuple[str, str]:
        """Self-registration: a new tenant with one SUBSCRIBER user. Returns (tenant_id, user_id)."""
        now = self._clock_ns()
        tenant_id, user_id = f"t_{secrets.token_hex(8)}", f"u_{secrets.token_hex(8)}"
        pw = hash_password(password)
        with self.db.tx() as c:
            if c.execute("SELECT 1 FROM users WHERE email = ?", (email.lower(),)).fetchone():
                raise SecurityError("EMAIL_TAKEN", "this email is already registered")
            c.execute(
                "INSERT INTO tenants (tenant_id, name, status, created_ns) VALUES (?, ?, 'ACTIVE', ?)",
                (tenant_id, name, now),
            )
            c.execute(
                "INSERT INTO users (user_id, tenant_id, email, password_hash, status, created_ns)"
                " VALUES (?, ?, ?, ?, 'ACTIVE', ?)",
                (user_id, tenant_id, email.lower(), pw, now),
            )
            c.execute(
                "INSERT INTO roles VALUES (?, ?, ?, 'self-registration')", (user_id, Role.SUBSCRIBER, now)
            )
            self.db.audit(
                c,
                at_ns=now,
                actor=f"user:{user_id}",
                tenant_id=tenant_id,
                action="TENANT_CREATED",
                target=tenant_id,
            )
        return tenant_id, user_id

    def create_staff(self, email: str, password: str, roles: set[Role], *, by: Principal | str) -> str:
        """Staff accounts live in the platform tenant. Only a TECH_ADMIN (or bootstrap) creates them."""
        if not roles or not roles <= STAFF_ROLES:
            raise SecurityError("ROLE_INVALID", "staff roles only")
        actor = by if isinstance(by, str) else by.actor
        if isinstance(by, Principal):
            self.authorize(by, Permission.TECH_MANAGE, PLATFORM_TENANT, action="STAFF_CREATE")
        elif by != "bootstrap" or self.db.one("SELECT 1 FROM roles WHERE role = ?", (Role.TECH_ADMIN,)):
            raise SecurityError("BOOTSTRAP_USED", "bootstrap is only for the first TECH_ADMIN")
        now = self._clock_ns()
        user_id = f"u_{secrets.token_hex(8)}"
        pw = hash_password(password)
        with self.db.tx() as c:
            c.execute(
                "INSERT INTO users (user_id, tenant_id, email, password_hash, status, created_ns)"
                " VALUES (?, ?, ?, ?, 'ACTIVE', ?)",
                (user_id, PLATFORM_TENANT, email.lower(), pw, now),
            )
            for role in sorted(roles):
                c.execute("INSERT INTO roles VALUES (?, ?, ?, ?)", (user_id, role, now, actor))
            self.db.audit(
                c,
                at_ns=now,
                actor=actor,
                tenant_id=PLATFORM_TENANT,
                action="STAFF_CREATED",
                target=user_id,
                detail={"roles": sorted(roles)},
            )
        return user_id

    def enroll_totp(self, principal: Principal) -> SecretValue:
        """Create the user's TOTP seed (stored sealed in the vault) and return it once for the app."""
        seed = secrets.token_bytes(20)
        encoded = SecretValue(base64.b32encode(seed).decode())
        ref = self.vault.seal(
            principal.tenant_id, principal.user_id, "totp", encoded, service=IDENTITY_SERVICE
        )
        with self.db.tx() as c:
            old = c.execute("SELECT totp_ref FROM users WHERE user_id = ?", (principal.user_id,)).fetchone()
            c.execute(
                "UPDATE users SET totp_ref = ?, totp_last_step = NULL WHERE user_id = ?",
                (ref, principal.user_id),
            )
            self.db.audit(
                c,
                at_ns=self._clock_ns(),
                actor=principal.actor,
                tenant_id=principal.tenant_id,
                action="TOTP_ENROLLED",
                target=principal.user_id,
            )
        if old is not None and old["totp_ref"]:
            self.vault.destroy(str(old["totp_ref"]), service=IDENTITY_SERVICE)
        return encoded

    # sessions ----------------------------------------------------------------------------------

    def login(self, email: str, password: str, totp_code: str | None = None) -> str:
        """Returns a session token. Wrong credentials and locked accounts give the same error."""
        now = self._clock_ns()
        row = self.db.one("SELECT * FROM users WHERE email = ?", (email.lower(),))
        refused = SecurityError("LOGIN_REFUSED", "wrong email or password, or account locked")
        if row is None:
            check_password(password, hash_password("x" * 12))  # same cost as a real check
            raise refused
        if row["status"] != "ACTIVE" or (row["locked_until_ns"] or 0) > now:
            raise refused
        tenant = self.db.one("SELECT status FROM tenants WHERE tenant_id = ?", (row["tenant_id"],))
        if tenant is None or tenant["status"] != "ACTIVE":
            raise refused
        if not check_password(password, row["password_hash"]):
            failed = int(row["failed_logins"]) + 1
            lock = now + LOCKOUT_NS if failed >= MAX_FAILED_LOGINS else None
            with self.db.tx() as c:
                c.execute(
                    "UPDATE users SET failed_logins = ?, locked_until_ns = ? WHERE user_id = ?",
                    (0 if lock else failed, lock, row["user_id"]),
                )
                self.db.audit(
                    c,
                    at_ns=now,
                    actor=f"user:{row['user_id']}",
                    tenant_id=row["tenant_id"],
                    action="LOGIN_FAILED",
                    target=row["user_id"],
                    detail={"locked": lock is not None},
                )
            raise refused
        strong = now if totp_code is not None and self._check_totp(row, totp_code, now) else None
        if totp_code is not None and strong is None:
            raise SecurityError("TOTP_REFUSED", "second factor refused")
        token = secrets.token_urlsafe(32)
        with self.db.tx() as c:
            c.execute(
                "INSERT INTO sessions (token_hash, user_id, tenant_id, created_ns, expires_ns,"
                " strong_auth_ns)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (_token_hash(token), row["user_id"], row["tenant_id"], now, now + SESSION_TTL_NS, strong),
            )
            c.execute(
                "UPDATE users SET failed_logins = 0, locked_until_ns = NULL WHERE user_id = ?",
                (row["user_id"],),
            )
            self.db.audit(
                c,
                at_ns=now,
                actor=f"user:{row['user_id']}",
                tenant_id=row["tenant_id"],
                action="LOGIN",
                target=row["user_id"],
                detail={"strong": strong is not None},
            )
        return token

    def step_up(self, principal: Principal, totp_code: str) -> Principal:
        """Second factor on an open session (needed before a privileged action)."""
        now = self._clock_ns()
        row = self.db.one("SELECT * FROM users WHERE user_id = ?", (principal.user_id,))
        if row is None or not self._check_totp(row, totp_code, now):
            raise SecurityError("TOTP_REFUSED", "second factor refused")
        with self.db.tx() as c:
            c.execute(
                "UPDATE sessions SET strong_auth_ns = ? WHERE token_hash = ?", (now, principal.session_hash)
            )
        return Principal(principal.user_id, principal.tenant_id, principal.roles, principal.session_hash, now)

    def _check_totp(self, row: object, code: str, now: int) -> bool:
        ref = row["totp_ref"]  # type: ignore[index]
        if not ref:
            return False
        seed = base64.b32decode(
            self.vault.open(
                str(ref),
                ServiceGrant(IDENTITY_SERVICE, row["tenant_id"], row["user_id"]),  # type: ignore[index]
            ).reveal()
        )
        step = now // 10**9 // TOTP_STEP_S
        last = row["totp_last_step"]  # type: ignore[index]
        for s in (step - 1, step, step + 1):
            if (last is None or s > int(last)) and hmac.compare_digest(totp(seed, s), code):
                with self.db.tx() as c:  # a code is accepted once (no replay)
                    c.execute("UPDATE users SET totp_last_step = ? WHERE user_id = ?", (s, row["user_id"]))  # type: ignore[index]
                return True
        return False

    def principal(self, token: str) -> Principal:
        now = self._clock_ns()
        refused = SecurityError("SESSION_INVALID", "not signed in")
        s = self.db.one("SELECT * FROM sessions WHERE token_hash = ?", (_token_hash(token),))
        if s is None or s["revoked_ns"] is not None or s["expires_ns"] <= now:
            raise refused
        user = self.db.one("SELECT status, tenant_id FROM users WHERE user_id = ?", (s["user_id"],))
        tenant = self.db.one("SELECT status FROM tenants WHERE tenant_id = ?", (s["tenant_id"],))
        if user is None or user["status"] != "ACTIVE" or tenant is None or tenant["status"] != "ACTIVE":
            raise refused
        roles = frozenset(
            Role(r["role"])
            for r in self.db.query("SELECT role FROM roles WHERE user_id = ?", (s["user_id"],))
        )
        return Principal(
            str(s["user_id"]), str(user["tenant_id"]), roles, str(s["token_hash"]), s["strong_auth_ns"]
        )

    def logout(self, principal: Principal) -> None:
        with self.db.tx() as c:
            c.execute(
                "UPDATE sessions SET revoked_ns = ? WHERE token_hash = ?",
                (self._clock_ns(), principal.session_hash),
            )

    # the gate ----------------------------------------------------------------------------------

    def authorize(self, principal: Principal, permission: Permission, tenant_id: str, *, action: str) -> None:
        """Allow ``action`` on ``tenant_id`` or raise. Cross-tenant and privileged access is audited."""
        now = self._clock_ns()
        if permission not in principal.permissions():
            self._deny(principal, tenant_id, action, "permission")
        if permission in OWN_TENANT_ONLY:
            if tenant_id != principal.tenant_id:
                self._deny(principal, tenant_id, action, "other tenant")
            return
        if principal.tenant_id != PLATFORM_TENANT or not principal.roles & STAFF_ROLES:
            self._deny(principal, tenant_id, action, "not staff")
        if permission in PRIVILEGED and (
            principal.strong_auth_ns is None or now - principal.strong_auth_ns > STRONG_AUTH_TTL_NS
        ):
            self._deny(principal, tenant_id, action, "second factor required")
        with self.db.tx() as c:
            self.db.audit(
                c,
                at_ns=now,
                actor=principal.actor,
                tenant_id=tenant_id,
                action=action,
                target=tenant_id,
                detail={"permission": permission},
            )

    def _deny(self, principal: Principal, tenant_id: str, action: str, why: str) -> None:
        with self.db.tx() as c:
            self.db.audit(
                c,
                at_ns=self._clock_ns(),
                actor=principal.actor,
                tenant_id=tenant_id,
                action="ACCESS_DENIED",
                target=action,
                detail={"why": why},
            )
        raise SecurityError("ACCESS_DENIED", f"{action}: {why}")

    def set_tenant_status(self, principal: Principal, tenant_id: str, status: str, reason: str) -> None:
        """Disable or re-enable a tenant (its sessions stop working at once)."""
        if status not in ("ACTIVE", "DISABLED"):
            raise SecurityError("TENANT_STATUS", status)
        if tenant_id == PLATFORM_TENANT:
            raise SecurityError("TENANT_STATUS", "the platform tenant cannot be disabled")
        self.authorize(principal, Permission.TECH_MANAGE, tenant_id, action=f"TENANT_{status}")
        now = self._clock_ns()
        with self.db.tx() as c:
            c.execute(
                "UPDATE tenants SET status = ?, disabled_ns = ?, disabled_reason = ? WHERE tenant_id = ?",
                (status, now if status == "DISABLED" else None, reason, tenant_id),
            )
            self.db.audit(
                c,
                at_ns=now,
                actor=principal.actor,
                tenant_id=tenant_id,
                action=f"TENANT_{status}",
                target=tenant_id,
                detail={"reason": reason},
            )
