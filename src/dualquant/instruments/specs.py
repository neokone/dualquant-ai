"""Versioned instrument specifications with per-field provenance (spec §4.2, §5.1, §10).

A spec may hold ``None`` for a field whose value is unknown; such a field must be marked
``UNKNOWN`` and any component that needs it refuses to build (``require``) instead of
inventing a value. Every known value carries one of OBSERVED / OFFICIAL_SPEC / ESTIMATED /
ASSUMPTION so reports can degrade their validation status accordingly.
"""

from __future__ import annotations

from datetime import date
from decimal import ROUND_DOWN, ROUND_HALF_EVEN, Decimal
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from dualquant.common.errors import ConfigurationError
from dualquant.common.events import EngineId


class Provenance(StrEnum):
    OBSERVED = "OBSERVED"
    OFFICIAL_SPEC = "OFFICIAL_SPEC"
    ESTIMATED = "ESTIMATED"
    ASSUMPTION = "ASSUMPTION"
    UNKNOWN = "UNKNOWN"


class InstrumentKind(StrEnum):
    CRYPTO_PERPETUAL = "CRYPTO_PERPETUAL"
    CRYPTO_FUTURE = "CRYPTO_FUTURE"
    GOLD_CFD = "GOLD_CFD"
    GOLD_FUTURE = "GOLD_FUTURE"


_ENGINE_KINDS = {
    EngineId.ENGINE_A_CRYPTO: {InstrumentKind.CRYPTO_PERPETUAL, InstrumentKind.CRYPTO_FUTURE},
    EngineId.ENGINE_B_GOLD: {InstrumentKind.GOLD_CFD, InstrumentKind.GOLD_FUTURE},
}

PosDec = Annotated[Decimal, Field(gt=0, allow_inf_nan=False)]
Rate = Annotated[Decimal, Field(ge=-1, le=1, allow_inf_nan=False)]

TRACKED_FIELDS = (
    "tick_size",
    "contract_size",
    "quantity_step",
    "min_quantity",
    "max_quantity",
    "maker_fee",
    "taker_fee",
    "margin_init",
    "margin_maint",
    "carry_interval_hours",
    "carry_rate_long",
    "carry_rate_short",
    "typical_spread_ticks",
)


class InstrumentSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    spec_version: str = Field(min_length=1)
    effective_date: date
    source: str = Field(min_length=1)
    engine_id: EngineId
    kind: InstrumentKind
    venue: str = Field(pattern=r"^[A-Z0-9_]{2,32}$")
    symbol: str = Field(pattern=r"^[A-Z0-9][A-Z0-9_\-/]{1,31}$")
    base_currency: str | None = None
    quote_currency: str = Field(min_length=3, max_length=8)
    settlement_currency: str = Field(min_length=3, max_length=8)
    quantity_unit: str = Field(min_length=1)

    tick_size: PosDec | None
    contract_size: PosDec | None
    quantity_step: PosDec | None
    min_quantity: PosDec | None
    max_quantity: PosDec | None
    maker_fee: Rate | None
    taker_fee: Rate | None
    margin_init: Annotated[Decimal, Field(gt=0, le=1)] | None
    margin_maint: Annotated[Decimal, Field(gt=0, le=1)] | None
    carry_interval_hours: Annotated[int, Field(gt=0, le=168)] | None
    carry_anchor_hour_utc: Annotated[int, Field(ge=0, le=23)] = 0
    carry_rate_long: Rate | None
    carry_rate_short: Rate | None
    triple_carry_weekday: Annotated[int, Field(ge=1, le=7)] | None = None
    typical_spread_ticks: Annotated[Decimal, Field(ge=0)] | None

    provenance: dict[str, Provenance]
    notes: str = ""

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.kind not in _ENGINE_KINDS[self.engine_id]:
            raise ValueError(f"{self.kind} does not belong to {self.engine_id}")
        missing = [f for f in TRACKED_FIELDS if f not in self.provenance]
        extra = [f for f in self.provenance if f not in TRACKED_FIELDS]
        if missing or extra:
            raise ValueError(
                f"provenance must cover exactly the tracked fields; missing={missing} extra={extra}"
            )
        for name in TRACKED_FIELDS:
            unknown_value = getattr(self, name) is None
            unknown_mark = self.provenance[name] is Provenance.UNKNOWN
            if unknown_value != unknown_mark:
                raise ValueError(f"{name}: value None must be marked UNKNOWN and vice versa")
        q = (self.quantity_step, self.min_quantity, self.max_quantity)
        if all(v is not None for v in q):
            step, lo, hi = q
            assert step is not None and lo is not None and hi is not None
            if lo > hi or lo % step != 0:
                raise ValueError("min_quantity must be <= max_quantity and a multiple of quantity_step")
        if (
            self.margin_init is not None
            and self.margin_maint is not None
            and self.margin_maint > self.margin_init
        ):
            raise ValueError("maintenance margin cannot exceed initial margin")
        return self

    @property
    def instrument_id(self) -> str:
        return f"{self.symbol}.{self.venue}"

    def require(self, *names: str) -> None:
        unknown = [n for n in names if getattr(self, n) is None]
        if unknown:
            raise ConfigurationError(
                "SPEC_UNKNOWN_FIELD", f"{self.instrument_id}: required fields are UNKNOWN: {unknown}"
            )

    def assumptions(self) -> list[str]:
        """Fields whose value is not backed by an official or observed source."""
        weak = {Provenance.ASSUMPTION, Provenance.ESTIMATED, Provenance.UNKNOWN}
        return sorted(f for f, p in self.provenance.items() if p in weak)

    # -- conversions (spec §5.3) -----------------------------------------------------------------
    def round_quantity(self, quantity: Decimal) -> Decimal:
        """Round *down* to the quantity step: never send more than intended."""
        self.require("quantity_step")
        assert self.quantity_step is not None
        return (quantity / self.quantity_step).to_integral_value(ROUND_DOWN) * self.quantity_step

    def round_price(self, price: Decimal) -> Decimal:
        self.require("tick_size")
        assert self.tick_size is not None
        return (price / self.tick_size).to_integral_value(ROUND_HALF_EVEN) * self.tick_size

    def tick_value(self) -> Decimal:
        """Profit-currency value of one tick for one quantity unit (lot or contract)."""
        self.require("tick_size", "contract_size")
        assert self.tick_size is not None and self.contract_size is not None
        return self.tick_size * self.contract_size

    def pnl(self, entry: Decimal, exit_: Decimal, quantity: Decimal, long: bool) -> Decimal:
        """Gross PnL in the quote (profit) currency for a linear instrument."""
        self.require("contract_size")
        assert self.contract_size is not None
        direction = Decimal(1) if long else Decimal(-1)
        return (exit_ - entry) * quantity * self.contract_size * direction


def load_spec(path: Path) -> InstrumentSpec:
    try:
        return InstrumentSpec.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    except (OSError, yaml.YAMLError, ValidationError) as exc:
        raise ConfigurationError("SPEC_INVALID", f"{path}: {exc}") from exc
