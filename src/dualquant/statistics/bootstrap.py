"""Stationary bootstrap confidence intervals for dependent returns (spec §11.3).

Politis, D. N. and Romano, J. P. (1994), "The Stationary Bootstrap", JASA 89(428): blocks of
geometric length with mean ``mean_block`` are resampled with wrap-around, which preserves short
range dependence that an IID bootstrap would destroy. Default mean block length is
``ceil(T ** (1/3))``, a common rate-based rule; it is a stated choice, not an optimum.
Intervals are percentile intervals; they are unreliable for very small samples.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np


def stationary_indices(n: int, mean_block: float, rng: np.random.Generator) -> np.ndarray:
    if n < 1 or mean_block < 1:
        raise ValueError("n >= 1 and mean_block >= 1 required")
    new_block = rng.random(n) < 1.0 / mean_block
    new_block[0] = True
    starts = rng.integers(0, n, n)
    t = np.arange(n)
    block_start = np.maximum.accumulate(np.where(new_block, t, 0))
    return np.asarray((starts[block_start] + (t - block_start)) % n)


@dataclass(frozen=True, slots=True)
class BootstrapCI:
    point: float
    low: float
    high: float
    confidence: float
    n_boot: int
    mean_block: float
    method: str


def bootstrap_ci(
    x: np.ndarray,
    statistic: Callable[[np.ndarray], float],
    rng: np.random.Generator,
    *,
    n_boot: int = 1000,
    confidence: float = 0.95,
    mean_block: float | None = None,
) -> BootstrapCI:
    x = np.asarray(x, dtype=float)
    if len(x) < 20:
        raise ValueError("bootstrap needs at least 20 observations")
    if not 0 < confidence < 1 or n_boot < 100:
        raise ValueError("confidence in (0, 1) and n_boot >= 100 required")
    block = mean_block if mean_block is not None else float(math.ceil(len(x) ** (1 / 3)))
    stats = np.array([statistic(x[stationary_indices(len(x), block, rng)]) for _ in range(n_boot)])
    alpha = (1 - confidence) / 2
    return BootstrapCI(
        point=float(statistic(x)),
        low=float(np.quantile(stats, alpha)),
        high=float(np.quantile(stats, 1 - alpha)),
        confidence=confidence,
        n_boot=n_boot,
        mean_block=block,
        method="stationary bootstrap (Politis-Romano 1994), percentile interval",
    )
