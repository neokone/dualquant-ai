"""Typed outcomes (spec §9.3): no component may signal success by returning ``None``."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum


class Outcome(StrEnum):
    PROCESSED = "PROCESSED"
    SIGNAL_REJECTED = "SIGNAL_REJECTED"
    INSUFFICIENT_DATA = "INSUFFICIENT_DATA"
    MODEL_ERROR = "MODEL_ERROR"
    ORDER_ACCEPTED = "ORDER_ACCEPTED"
    ORDER_REFUSED = "ORDER_REFUSED"
    FILL_SIMULATED = "FILL_SIMULATED"
    NOT_IMPLEMENTED = "NOT_IMPLEMENTED"


_SUCCESS = frozenset({Outcome.PROCESSED, Outcome.ORDER_ACCEPTED, Outcome.FILL_SIMULATED})


@dataclass(frozen=True, slots=True)
class Result[T]:
    outcome: Outcome
    value: T | None = None
    reason_code: str | None = None
    detail: str = ""
    context: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.ok and self.reason_code is not None:
            raise ValueError("a successful result cannot carry a refusal reason code")
        if not self.ok and not self.reason_code:
            raise ValueError(f"outcome {self.outcome} requires a stable reason_code")

    @property
    def ok(self) -> bool:
        return self.outcome in _SUCCESS

    @classmethod
    def success(cls, outcome: Outcome, value: T | None = None, detail: str = "") -> Result[T]:
        return cls(outcome=outcome, value=value, detail=detail)

    @classmethod
    def failure(cls, outcome: Outcome, reason_code: str, detail: str = "", **context: str) -> Result[T]:
        return cls(outcome=outcome, reason_code=reason_code, detail=detail, context=dict(context))
