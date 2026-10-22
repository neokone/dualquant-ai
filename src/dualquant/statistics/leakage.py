"""Empirical look-ahead probe for signals and regime classifiers (spec §23 Phase 7).

A causal model's output at bar ``t`` cannot change when bars after ``t`` change. The probe runs
the model on the original bars and on copies whose future (from each cut point) is rewritten,
and reports every prefix difference. ``make`` receives the frame being probed, so a pipeline
that precomputes features on the whole dataset (the usual source of leaks) is exercised too.
Two futures are tried per cut: the past mirrored in log-price around the last known close
(every future move reversed) and an independent random path. The probe complements, not
replaces, code review: a model that leaks only for specific futures may pass a finite probe.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Protocol

import numpy as np
import pandas as pd

from dualquant.strategies.signals import BarView


class Updatable(Protocol):
    def update(self, bar: BarView) -> object: ...


@dataclass(frozen=True, slots=True)
class LeakFinding:
    cut: int
    future: str
    first_difference: int


def _close_times(frame: pd.DataFrame) -> list[int]:
    """Bar close times (ns) from an open-time index; zeros when the index carries no clock."""
    index = frame.index
    if not isinstance(index, pd.DatetimeIndex) or len(index) < 2:
        return [0] * len(frame)
    opens = index.as_unit("ns").asi8  # type: ignore[attr-defined]
    step = int(np.median(np.diff(opens)))
    return [int(t) + step for t in opens]


def _outputs(model: Updatable, frame: pd.DataFrame) -> list[object]:
    cols = [frame[c].to_numpy(dtype=float) for c in ("open", "high", "low", "close")]
    return [
        model.update(BarView(float(o), float(h), float(lo), float(c), ts))
        for o, h, lo, c, ts in zip(*cols, _close_times(frame), strict=True)
    ]


def _mirror_future(frame: pd.DataFrame, cut: int) -> pd.DataFrame:
    out = frame.copy()
    c2 = float(frame["close"].iloc[cut - 1]) ** 2
    src = {k: frame[k].to_numpy(dtype=float) for k in ("open", "high", "low", "close")}
    for col, from_col in (("open", "open"), ("high", "low"), ("low", "high"), ("close", "close")):
        values = src[col].copy()
        values[cut:] = c2 / src[from_col][cut:]
        out[col] = values
    return out


def _rewrite_future(frame: pd.DataFrame, cut: int, rng: np.random.Generator) -> pd.DataFrame:
    out = frame.copy()
    factor = np.ones(len(out))
    factor[cut:] = np.exp(np.cumsum(rng.normal(0.0, 0.01, len(out) - cut)))  # a different future
    for col in ("open", "high", "low", "close"):
        out[col] = out[col].to_numpy(dtype=float) * factor
    return out


def probe_causality(
    make: Callable[[pd.DataFrame], Updatable], bars: pd.DataFrame, cuts: Sequence[int], seed: int = 0
) -> list[LeakFinding]:
    base = _outputs(make(bars), bars)
    rng = np.random.default_rng(seed)
    findings = []
    for cut in cuts:
        if not 0 < cut < len(bars):
            raise ValueError(f"cut {cut} outside the series")
        for label, future in (
            ("mirrored", _mirror_future(bars, cut)),
            ("random", _rewrite_future(bars, cut, rng)),
        ):
            other = _outputs(make(future), future)
            diff = next((i for i in range(cut) if other[i] != base[i]), None)
            if diff is not None:
                findings.append(LeakFinding(cut, label, diff))
    return findings
