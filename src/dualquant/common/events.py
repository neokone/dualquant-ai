"""Canonical market event schema (spec §7.1) and deterministic ordering (spec §9.2).

Timestamps are integer nanoseconds since the Unix epoch, UTC. This matches the native
resolution of Nautilus Trader; the *precision of the source* is carried separately in
``time_precision_ns`` so that a minute bar is never presented as nanosecond-accurate.
"""

from __future__ import annotations

import hashlib
import json
import math
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

SCHEMA_VERSION = "1.0.0"

NonNegativeNs = Annotated[int, Field(ge=0)]


class EngineId(StrEnum):
    ENGINE_A_CRYPTO = "ENGINE_A_CRYPTO"
    ENGINE_B_GOLD = "ENGINE_B_GOLD"


class EventType(StrEnum):
    BAR = "BAR"
    TRADE = "TRADE"
    QUOTE = "QUOTE"
    FUNDING_RATE = "FUNDING_RATE"
    INSTRUMENT_STATUS = "INSTRUMENT_STATUS"


class Side(StrEnum):
    BUY = "BUY"
    SELL = "SELL"
    NONE = "NONE"


class QualityStatus(StrEnum):
    VALID = "VALID"
    SUSPECT = "SUSPECT"
    QUARANTINED = "QUARANTINED"


class MarketEvent(BaseModel):
    """Immutable canonical event. Construction fails on any causally impossible timestamp."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    schema_version: str = SCHEMA_VERSION
    engine_id: EngineId
    venue: str = Field(min_length=1)
    instrument_id: str = Field(min_length=1)
    instrument_type: str = Field(min_length=1)
    event_type: EventType

    event_time: NonNegativeNs
    received_time: NonNegativeNs
    available_time: NonNegativeNs
    ingestion_time: NonNegativeNs
    sequence: Annotated[int, Field(ge=0)]
    time_precision_ns: Annotated[int, Field(gt=0)]

    price: Decimal | None = None
    quantity: Decimal | None = None
    side: Side = Side.NONE
    payload: dict[str, str] = Field(default_factory=dict)

    currency: str = Field(min_length=3, max_length=8)
    provider: str = Field(min_length=1)
    source_id: str = Field(min_length=1)
    dataset_id: str = Field(min_length=1)
    synthetic: bool

    quality: QualityStatus = QualityStatus.VALID
    missing_fields: tuple[str, ...] = ()

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.received_time < self.event_time:
            raise ValueError("received_time precedes event_time")
        if self.available_time < self.received_time:
            raise ValueError("available_time precedes received_time")
        if self.ingestion_time < self.received_time:
            raise ValueError("ingestion_time precedes received_time")
        for name in ("price", "quantity"):
            value = getattr(self, name)
            if value is not None and (not value.is_finite() or value < 0):
                raise ValueError(f"{name} must be finite and non-negative, got {value}")
        if self.price is not None and self.price == 0 and self.event_type in (EventType.TRADE, EventType.BAR):
            raise ValueError("zero price is impossible for a trade or bar")
        for key, raw in self.payload.items():
            if key.endswith("_num"):
                num = float(raw)
                if not math.isfinite(num):
                    raise ValueError(f"payload field {key} is not finite")
        return self

    @property
    def event_id(self) -> str:
        """Stable identifier derived from content (independent of ingestion time)."""
        body = self.model_dump(mode="json", exclude={"ingestion_time", "quality", "missing_fields"})
        digest = hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode())
        return digest.hexdigest()[:32]

    def sort_key(self) -> tuple[int, int, str, int, str]:
        """Total, stable order: availability first, then market time, venue, sequence, content."""
        return (self.available_time, self.event_time, self.venue, self.sequence, self.event_id)


def ordered(events: list[MarketEvent]) -> list[MarketEvent]:
    """Deterministic processing order. Duplicate event ids are rejected, never silently merged."""
    seen: set[str] = set()
    for event in events:
        if event.event_id in seen:
            raise ValueError(f"duplicate event {event.event_id}")
        seen.add(event.event_id)
    return sorted(events, key=MarketEvent.sort_key)
