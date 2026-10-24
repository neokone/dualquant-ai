"""Versioned plan catalog, entitlements, billing policy and the three capitals (spec §17.3).

Plans are data (``config/platform/plans.yaml``), never ``if plan == ...`` in code. A plan without
an owner-validated price and capital band is not sellable. Risk limits never come from a plan
label: the plan caps what may be asked, the risk engine computes limits from verified capital.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from dualquant.common.errors import BillingError, ConfigurationError
from dualquant.platform.db import PlatformDB

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_CATALOG = ROOT / "config/platform/plans.yaml"
DEFAULT_POLICY = ROOT / "config/platform/billing_policy.yaml"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Price(_Strict):
    amount_minor: int | None = Field(default=None, gt=0)
    period: Literal["MONTH", "YEAR"]


class CapitalBand(_Strict):
    min_usd: Decimal | None = Field(default=None, ge=0)
    max_usd: Decimal | None = Field(default=None, gt=0)
    verification: Literal["EXCHANGE_EQUITY"]


class Plan(_Strict):
    plan_id: str = Field(pattern=r"^[A-Z][A-Z0-9_]{1,31}$")
    owner_validated: str | None = None  # ISO date of the owner's pricing decision
    price: Price
    capital: CapitalBand
    support: str
    engines: tuple[Literal["ENGINE_A_CRYPTO", "ENGINE_B_GOLD"], ...]
    venues: tuple[str, ...]
    instruments: tuple[str, ...]  # venue instrument ids the plan may trade
    max_api_connections: int = Field(ge=0)
    max_accounts: int = Field(ge=0)
    max_strategies: int = Field(ge=0)
    max_orders_per_second: float = Field(gt=0)
    alerts: tuple[Literal["EMAIL", "TELEGRAM", "WEBHOOK"], ...]
    analytics: Literal["BASIC", "FULL"]
    max_risk_level: Literal["LOW", "MEDIUM", "HIGH"]
    max_notional_usd: Decimal | None = Field(default=None, gt=0)
    live_allowed: bool

    @model_validator(mode="after")
    def _band(self) -> Plan:
        lo, hi = self.capital.min_usd, self.capital.max_usd
        if lo is not None and hi is not None and lo >= hi:
            raise ValueError(f"{self.plan_id}: capital min must be below max")
        return self

    @property
    def sellable(self) -> bool:
        c = self.capital
        return (
            self.owner_validated is not None
            and self.price.amount_minor is not None
            and c.min_usd is not None
            and c.max_usd is not None
        )


class Catalog(_Strict):
    version: int = Field(ge=1)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    plans: tuple[Plan, ...]

    @model_validator(mode="after")
    def _unique(self) -> Catalog:
        ids = [p.plan_id for p in self.plans]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate plan_id")
        return self

    def plan(self, plan_id: str) -> Plan:
        for p in self.plans:
            if p.plan_id == plan_id:
                return p
        raise BillingError("PLAN_UNKNOWN", f"no plan {plan_id} in catalog v{self.version}")

    def canonical(self) -> str:
        return json.dumps(self.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))

    def sha256(self) -> str:
        return hashlib.sha256(self.canonical().encode()).hexdigest()


class BillingPolicy(_Strict):
    version: int = Field(ge=1)
    trial_days: int = Field(ge=0)
    trial_allows_live: bool
    past_due_days: int = Field(ge=0)
    grace_days: int = Field(ge=0)
    grace_allows_new_live: bool
    renewal_slack_hours: int = Field(ge=0)
    lost_rights_policy: Literal["REDUCE_ONLY"]
    webhook_tolerance_s: int = Field(gt=0, le=3600)
    capital_verification_max_age_hours: int = Field(gt=0)
    capital_tolerance: Decimal = Field(ge=0, lt=1)


def load_catalog(path: Path = DEFAULT_CATALOG) -> Catalog:
    try:
        return Catalog.model_validate(yaml.safe_load(path.read_text()))
    except (OSError, ValueError) as exc:
        raise ConfigurationError("PLAN_CATALOG", f"{path}: {exc}") from exc


def load_policy(path: Path = DEFAULT_POLICY) -> BillingPolicy:
    try:
        return BillingPolicy.model_validate(yaml.safe_load(path.read_text()))
    except (OSError, ValueError) as exc:
        raise ConfigurationError("BILLING_POLICY", f"{path}: {exc}") from exc


class CatalogStore:
    """Catalog versions are stored once and never edited; the latest version is the one on sale."""

    def __init__(self, db: PlatformDB) -> None:
        self.db = db
        self._parsed: dict[tuple[int, str, str], Catalog] = {}

    def publish(self, catalog: Catalog, *, actor: str, at_ns: int) -> None:
        with self.db.tx() as c:
            row = c.execute(
                "SELECT sha256 FROM plan_catalogs WHERE version = ?", (catalog.version,)
            ).fetchone()
            if row is not None:
                if row["sha256"] != catalog.sha256():
                    raise ConfigurationError(
                        "PLAN_CATALOG_EDITED", f"catalog v{catalog.version} exists with other content"
                    )
                return
            last = c.execute("SELECT MAX(version) AS v FROM plan_catalogs").fetchone()["v"]
            if last is not None and catalog.version <= int(last):
                raise ConfigurationError("PLAN_CATALOG_ORDER", f"v{catalog.version} is not after v{last}")
            c.execute(
                "INSERT INTO plan_catalogs VALUES (?, ?, ?, ?)",
                (catalog.version, catalog.sha256(), catalog.canonical(), at_ns),
            )
            self.db.audit(
                c,
                at_ns=at_ns,
                actor=actor,
                tenant_id=None,
                action="CATALOG_PUBLISHED",
                target=f"v{catalog.version}",
                detail={"sha256": catalog.sha256()},
            )

    def get(self, version: int) -> Catalog:
        """The stored catalog, re-checked against its hash. Parsed versions are kept (catalogs are
        frozen); a stored body that changes no longer matches the cache key and is checked again."""
        row = self.db.one("SELECT sha256, body FROM plan_catalogs WHERE version = ?", (version,))
        if row is None:
            raise BillingError("PLAN_CATALOG_MISSING", f"catalog v{version} was never published")
        key = (version, str(row["sha256"]), hashlib.sha256(str(row["body"]).encode()).hexdigest())
        cached = self._parsed.get(key)
        if cached is not None:
            return cached
        catalog = Catalog.model_validate_json(row["body"])
        if catalog.sha256() != row["sha256"]:
            raise BillingError("PLAN_CATALOG_TAMPERED", f"catalog v{version} does not match its hash")
        self._parsed[key] = catalog
        return catalog

    def latest(self) -> Catalog:
        row = self.db.one("SELECT MAX(version) AS v FROM plan_catalogs")
        if row is None or row["v"] is None:
            raise BillingError("PLAN_CATALOG_MISSING", "no catalog published")
        return self.get(int(row["v"]))


# capital -------------------------------------------------------------------------------------


class CapitalKind(StrEnum):
    DECLARED_CAPITAL = "DECLARED_CAPITAL"
    VERIFIED_ACCOUNT_EQUITY = "VERIFIED_ACCOUNT_EQUITY"
    BOT_ALLOCATED_CAPITAL = "BOT_ALLOCATED_CAPITAL"


@dataclass(frozen=True, slots=True)
class Capital:
    declared_usd: Decimal | None
    verified_equity_usd: Decimal | None
    verified_ns: int | None
    allocated_usd: Decimal | None

    def live_blockers(self, plan: Plan, policy: BillingPolicy, now_ns: int) -> list[str]:
        """Reasons the three capitals do not allow LIVE; empty means consistent (spec §17.1, §17.3)."""
        out: list[str] = []
        v, a, d = self.verified_equity_usd, self.allocated_usd, self.declared_usd
        if v is None or self.verified_ns is None:
            return ["equity never verified on the exchange"]
        if now_ns - self.verified_ns > policy.capital_verification_max_age_hours * 3600 * 10**9:
            out.append("verified equity is stale")
        if a is None or a <= 0:
            out.append("no capital allocated to the bot")
        elif a > v:
            out.append("allocated capital exceeds verified equity")
        if d is not None and v > 0 and abs(d - v) / v > policy.capital_tolerance:
            out.append("declared capital differs from verified equity")
        lo, hi = plan.capital.min_usd, plan.capital.max_usd
        if lo is None or hi is None:
            out.append(f"plan {plan.plan_id} has no validated capital band")
        elif a is not None and not lo <= a <= hi:
            out.append(f"allocated capital outside the {plan.plan_id} band")
        return out
