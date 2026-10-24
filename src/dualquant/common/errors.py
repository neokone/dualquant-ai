"""Classified exceptions (spec §9.3).

Every error carries a stable machine-readable ``code`` so that reports, refusals and
exit statuses can be aggregated without parsing messages.
"""

from __future__ import annotations

from enum import StrEnum


class ErrorCategory(StrEnum):
    DATA = "DATA"
    CONFIGURATION = "CONFIGURATION"
    MODEL = "MODEL"
    RISK = "RISK"
    STORAGE = "STORAGE"
    SIMULATED_EXECUTION = "SIMULATED_EXECUTION"
    EXECUTION = "EXECUTION"
    SECURITY = "SECURITY"
    BILLING = "BILLING"
    SYSTEM = "SYSTEM"


class DualQuantError(Exception):
    """Base error. ``recoverable=False`` means the experiment must stop with a non-zero status."""

    category: ErrorCategory = ErrorCategory.SYSTEM
    recoverable: bool = False

    def __init__(self, code: str, message: str, *, recoverable: bool | None = None) -> None:
        if not code or not code.isupper():
            raise ValueError(f"error code must be a non-empty UPPER_CASE identifier, got {code!r}")
        super().__init__(f"[{self.category}:{code}] {message}")
        self.code = code
        self.message = message
        if recoverable is not None:
            self.recoverable = recoverable


class DataError(DualQuantError):
    category = ErrorCategory.DATA


class ConfigurationError(DualQuantError):
    category = ErrorCategory.CONFIGURATION


class ModelError(DualQuantError):
    category = ErrorCategory.MODEL


class RiskError(DualQuantError):
    category = ErrorCategory.RISK


class StorageError(DualQuantError):
    category = ErrorCategory.STORAGE


class SimulatedExecutionError(DualQuantError):
    category = ErrorCategory.SIMULATED_EXECUTION


class SecurityError(DualQuantError):
    """Access refused, authentication failed or a secret could not be used. Never recoverable."""

    category = ErrorCategory.SECURITY


class BillingError(DualQuantError):
    category = ErrorCategory.BILLING


class SystemFailure(DualQuantError):
    category = ErrorCategory.SYSTEM


class CausalityViolation(DataError):
    """Information was used before it was available. Never recoverable."""

    recoverable = False
