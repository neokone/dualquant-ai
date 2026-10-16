"""Regime diagnostics: stability, switch frequency, detection delay, false switches (spec §11.1)."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from itertools import pairwise


@dataclass(frozen=True, slots=True)
class RegimeDiagnostics:
    bars: int
    labelled: int
    switches: int
    switches_per_1000_bars: float | None
    mean_dwell_bars: float | None
    agreement: float | None
    true_changes: int
    detected_changes: int
    mean_detection_delay_bars: float | None
    false_switches: int


def diagnose(
    predicted: Sequence[str | None],
    truth: Sequence[str] | None = None,
    to_truth: Callable[[str], str] = lambda s: s,
) -> RegimeDiagnostics:
    """``to_truth`` maps a predicted label to the truth vocabulary (e.g. vol axis only)."""
    if truth is not None and len(truth) != len(predicted):
        raise ValueError("predicted and truth must have the same length")
    labelled = [i for i, p in enumerate(predicted) if p is not None]
    switches = sum(1 for a, b in pairwise(labelled) if predicted[a] != predicted[b])
    n = len(labelled)
    dwell = n / (switches + 1) if n else None
    agreement = delay = None
    changes = detected = false = 0
    if truth is not None and n:
        mapped = {i: to_truth(predicted[i]) for i in labelled}  # type: ignore[arg-type]
        agreement = sum(1 for i in labelled if mapped[i] == truth[i]) / n
        bounds = [i for i in range(1, len(truth)) if truth[i] != truth[i - 1]] + [len(truth)]
        delays = []
        for k, start in enumerate(bounds[:-1]):
            if start < labelled[0]:
                continue
            changes += 1
            hit = next((j for j in range(start, bounds[k + 1]) if mapped.get(j) == truth[start]), None)
            if hit is not None:
                detected += 1
                delays.append(hit - start)
        delay = sum(delays) / len(delays) if delays else None
        false = sum(1 for a, b in pairwise(labelled) if mapped[a] != mapped[b] and mapped[b] != truth[b])
    return RegimeDiagnostics(
        bars=len(predicted),
        labelled=n,
        switches=switches,
        switches_per_1000_bars=switches / n * 1000 if n else None,
        mean_dwell_bars=dwell,
        agreement=agreement,
        true_changes=changes,
        detected_changes=detected,
        mean_detection_delay_bars=delay,
        false_switches=false,
    )
