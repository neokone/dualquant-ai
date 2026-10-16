"""Data quality checks for OHLCV bar frames (spec §7.2).

Checks never drop rows silently: they report findings with a severity and an action, and the
caller decides (quarantine, correction or retention) and records that decision.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

import numpy as np
import pandas as pd

REQUIRED_COLUMNS = ("open", "high", "low", "close", "volume")


class Severity(StrEnum):
    INFO = "INFO"
    WARNING = "WARNING"
    CRITICAL = "CRITICAL"


@dataclass(frozen=True, slots=True)
class Finding:
    check: str
    severity: Severity
    count: int
    action: str
    sample: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class QualityReport:
    rows: int
    findings: tuple[Finding, ...] = field(default_factory=tuple)

    @property
    def passed(self) -> bool:
        return not any(f.severity is Severity.CRITICAL for f in self.findings)

    def codes(self) -> set[str]:
        return {f.check for f in self.findings}


def _sample(index: pd.Index, mask: np.ndarray) -> tuple[str, ...]:
    return tuple(str(x) for x in index[mask][:5])


def check_bars(frame: pd.DataFrame, expected_freq: pd.Timedelta, *, max_gap_factor: int = 1) -> QualityReport:
    findings: list[Finding] = []
    missing = [c for c in REQUIRED_COLUMNS if c not in frame.columns]
    if missing:
        return QualityReport(
            len(frame),
            (Finding("MISSING_COLUMNS", Severity.CRITICAL, len(missing), "reject dataset", tuple(missing)),),
        )
    idx = frame.index
    if not isinstance(idx, pd.DatetimeIndex) or idx.tz is None or str(idx.tz) != "UTC":
        return QualityReport(
            len(frame),
            (
                Finding(
                    "INDEX_NOT_UTC",
                    Severity.CRITICAL,
                    len(frame),
                    "reject dataset: timestamps must be tz-aware UTC",
                ),
            ),
        )
    if len(frame) == 0:
        return QualityReport(0, (Finding("EMPTY", Severity.CRITICAL, 0, "reject dataset"),))

    dup = idx.duplicated(keep=False)
    if dup.any():
        findings.append(
            Finding(
                "DUPLICATE_TIMESTAMP",
                Severity.CRITICAL,
                int(dup.sum()),
                "quarantine duplicates",
                _sample(idx, dup),
            )
        )
    if not idx.is_monotonic_increasing:
        back = np.zeros(len(idx), dtype=bool)
        back[1:] = idx[1:] < idx[:-1]
        findings.append(
            Finding(
                "NON_MONOTONIC_TIME",
                Severity.CRITICAL,
                int(back.sum()),
                "reject until re-sequenced",
                _sample(idx, back),
            )
        )

    values = frame[list(REQUIRED_COLUMNS)].to_numpy(dtype=float)
    nonfinite = ~np.isfinite(values).all(axis=1)
    if nonfinite.any():
        findings.append(
            Finding(
                "NON_FINITE_VALUE",
                Severity.CRITICAL,
                int(nonfinite.sum()),
                "quarantine rows",
                _sample(idx, nonfinite),
            )
        )
    o, h, lo, c, v = (frame[col].to_numpy(dtype=float) for col in REQUIRED_COLUMNS)
    with np.errstate(invalid="ignore"):
        impossible = (
            (lo <= 0) | (h < np.maximum(o, c)) | (lo > np.minimum(o, c)) | (h < lo) | (v < 0)
        ) & ~nonfinite
    if impossible.any():
        findings.append(
            Finding(
                "IMPOSSIBLE_OHLCV",
                Severity.CRITICAL,
                int(impossible.sum()),
                "quarantine rows",
                _sample(idx, impossible),
            )
        )

    if len(idx) > 1 and idx.is_monotonic_increasing:
        deltas = idx[1:] - idx[:-1]
        gap = np.zeros(len(idx), dtype=bool)
        gap[1:] = deltas > expected_freq * max_gap_factor
        if gap.any():
            findings.append(
                Finding(
                    "COVERAGE_GAP",
                    Severity.WARNING,
                    int(gap.sum()),
                    "flag experiment window; never forward-fill silently",
                    _sample(idx, gap),
                )
            )
        irregular = np.zeros(len(idx), dtype=bool)
        irregular[1:] = (deltas % expected_freq) != pd.Timedelta(0)
        if irregular.any():
            findings.append(
                Finding(
                    "OFF_GRID_TIMESTAMP",
                    Severity.WARNING,
                    int(irregular.sum()),
                    "investigate source granularity",
                    _sample(idx, irregular),
                )
            )
    zero_vol = (v == 0) & ~nonfinite
    if zero_vol.any():
        findings.append(Finding("ZERO_VOLUME", Severity.INFO, int(zero_vol.sum()), "keep and flag"))
    return QualityReport(len(frame), tuple(findings))
