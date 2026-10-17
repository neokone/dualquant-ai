"""Selection-bias controls: Probabilistic/Deflated Sharpe ratio and PBO via CSCV (spec §11.3).

References (formulas implemented as published; limits stated in each docstring):
- Bailey, D. H. and López de Prado, M. (2012), "The Sharpe Ratio Efficient Frontier",
  Journal of Risk 15(2): Probabilistic Sharpe Ratio (PSR).
- Bailey, D. H. and López de Prado, M. (2014), "The Deflated Sharpe Ratio: Correcting for
  Selection Bias, Backtest Overfitting and Non-Normality", Journal of Portfolio Management 40(5).
- Bailey, D. H., Borwein, J., López de Prado, M. and Zhu, Q. J. (2017), "The Probability of
  Backtest Overfitting", Journal of Computational Finance 20(4): CSCV.
All Sharpe ratios here are *per period* (not annualised), as the formulas require.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from statistics import NormalDist

import numpy as np

EULER_GAMMA = 0.5772156649015329
_N = NormalDist()


def sharpe_per_period(x: np.ndarray) -> float:
    """Mean / sample std; 0.0 for a flat series (a never-exposed strategy has no edge)."""
    x = np.asarray(x, dtype=float)
    if len(x) < 2:
        raise ValueError("need at least two returns")
    sd = float(x.std(ddof=1))
    return float(x.mean() / sd) if sd > 0 else 0.0


def _moments(x: np.ndarray) -> tuple[float, float]:
    """Sample skewness and (non-excess) kurtosis."""
    c = x - x.mean()
    m2 = float(np.mean(c**2))
    if m2 == 0:
        return 0.0, 3.0
    return float(np.mean(c**3) / m2**1.5), float(np.mean(c**4) / m2**2)


def probabilistic_sharpe(returns: np.ndarray, sr_benchmark: float = 0.0) -> float:
    """PSR: probability that the true per-period Sharpe exceeds ``sr_benchmark``.

    Assumes stationary returns; it corrects for skewness and kurtosis but not for serial
    correlation, which inflates confidence when returns are autocorrelated.
    """
    x = np.asarray(returns, dtype=float)
    sr = sharpe_per_period(x)
    skew, kurt = _moments(x)
    denom = 1 - skew * sr + (kurt - 1) / 4 * sr**2
    if denom <= 0:
        raise ValueError("non-positive PSR variance term: moments inconsistent with this Sharpe")
    return _N.cdf((sr - sr_benchmark) * math.sqrt(len(x) - 1) / math.sqrt(denom))


def expected_max_sharpe(n_trials: int, sharpe_variance: float) -> float:
    """Expected maximum per-period Sharpe of ``n_trials`` unskilled trials (DSR benchmark SR0)."""
    if n_trials < 1 or sharpe_variance < 0:
        raise ValueError("n_trials >= 1 and sharpe_variance >= 0 required")
    if n_trials == 1:
        return 0.0
    a = _N.inv_cdf(1 - 1 / n_trials)
    b = _N.inv_cdf(1 - 1 / (n_trials * math.e))
    return math.sqrt(sharpe_variance) * ((1 - EULER_GAMMA) * a + EULER_GAMMA * b)


@dataclass(frozen=True, slots=True)
class DeflatedSharpe:
    sharpe: float
    benchmark_sharpe: float
    n_trials: int
    trial_sharpe_variance: float
    n_obs: int
    dsr: float


def deflated_sharpe(
    returns: np.ndarray, trial_sharpes: Sequence[float], n_trials: int | None = None
) -> DeflatedSharpe:
    """DSR of the selected strategy given the per-period Sharpes of every trial considered.

    ``n_trials`` may exceed ``len(trial_sharpes)`` when more attempts were made than are
    available as return series; the variance is then estimated from those available.
    Correlated trials make the effective number of trials smaller than ``n_trials``: using the
    raw count is conservative.
    """
    n = n_trials if n_trials is not None else len(trial_sharpes)
    if n < len(trial_sharpes) or not trial_sharpes:
        raise ValueError("n_trials must cover every trial sharpe provided")
    var = float(np.var(trial_sharpes, ddof=1)) if len(trial_sharpes) > 1 else 0.0
    sr0 = expected_max_sharpe(n, var)
    x = np.asarray(returns, dtype=float)
    return DeflatedSharpe(sharpe_per_period(x), sr0, n, var, len(x), probabilistic_sharpe(x, sr0))


@dataclass(frozen=True, slots=True)
class PBOResult:
    # share of informative combinations whose IS-best ranks at or below the OOS median;
    # None when no combination is informative (see n_degenerate)
    pbo: float | None
    n_combinations: int
    n_splits: int
    n_strategies: int
    logits: tuple[float, ...]
    is_best_oos_sharpe_median: float
    prob_oos_loss: float
    # combinations with a tied IS maximum or identical OOS Sharpe for every configuration
    # (typically strategies halted and flat for a whole half): no ranking, excluded from pbo
    n_degenerate: int = 0


def _rank_desc_to_unit(values: np.ndarray, idx: int) -> float:
    """Relative rank of ``values[idx]`` in (0, 1): (rank) / (N + 1), ties averaged, best = N."""
    v = values[idx]
    below = float(np.sum(values < v))
    ties = float(np.sum(values == v))
    rank = below + (ties + 1) / 2
    return rank / (len(values) + 1)


def pbo_cscv(returns: np.ndarray, n_splits: int = 10) -> PBOResult:
    """Probability of backtest overfitting by combinatorially symmetric cross-validation.

    ``returns`` is T x N: one column per configuration, aligned rows. Rows are split into
    ``n_splits`` contiguous blocks; each half of the blocks is in turn the selection set.
    The selection metric is the per-period Sharpe. CSCV ignores serial dependence across block
    boundaries and assumes every configuration was evaluated on the same rows. Combinations
    where the selection is a tie or the OOS ranking is constant carry no information: counting
    them would pull PBO toward 0.5, so they are excluded and reported in ``n_degenerate``.
    """
    m = np.asarray(returns, dtype=float)
    if m.ndim != 2 or m.shape[1] < 2:
        raise ValueError("returns must be T x N with N >= 2")
    if n_splits < 2 or n_splits % 2 or m.shape[0] < 2 * n_splits:
        raise ValueError("n_splits must be even, >= 2, with at least 2 rows per block")
    if not np.all(np.isfinite(m)):
        raise ValueError("returns must be finite")
    blocks = np.array_split(np.arange(m.shape[0]), n_splits)
    logits, oos_best, degenerate = [], [], 0
    for combo in itertools.combinations(range(n_splits), n_splits // 2):
        is_rows = np.concatenate([blocks[i] for i in combo])
        oos_rows = np.concatenate([blocks[i] for i in range(n_splits) if i not in combo])
        is_sr = np.array([sharpe_per_period(m[is_rows, j]) for j in range(m.shape[1])])
        oos_sr = np.array([sharpe_per_period(m[oos_rows, j]) for j in range(m.shape[1])])
        best = int(np.argmax(is_sr))  # first maximum: deterministic
        oos_best.append(float(oos_sr[best]))
        if np.sum(is_sr == is_sr[best]) > 1 or np.all(oos_sr == oos_sr[0]):
            degenerate += 1
            continue
        w = _rank_desc_to_unit(oos_sr, best)
        logits.append(math.log(w / (1 - w)))
    lg = np.array(logits)
    return PBOResult(
        pbo=float(np.mean(lg <= 0)) if len(lg) else None,
        n_combinations=len(oos_best),
        n_splits=n_splits,
        n_strategies=m.shape[1],
        logits=tuple(logits),
        is_best_oos_sharpe_median=float(np.median(oos_best)),
        prob_oos_loss=float(np.mean(np.array(oos_best) < 0)),
        n_degenerate=degenerate,
    )


@dataclass(frozen=True, slots=True)
class NeighborStability:
    chosen_score: float
    neighbors: int
    neighbor_mean: float | None
    neighbor_min: float | None
    share_neighbors_positive: float | None


def neighbor_stability(
    scores: Mapping[tuple[float | int, ...], float],
    chosen: tuple[float | int, ...],
    axes: Sequence[Sequence[float | int]],
) -> NeighborStability:
    """Scores of grid points one step away from ``chosen`` on a single axis (sensitivity)."""
    if chosen not in scores:
        raise ValueError("chosen point not scored")
    neigh = []
    for d, axis in enumerate(axes):
        pos = list(axis).index(chosen[d])
        for step in (-1, 1):
            if 0 <= pos + step < len(axis):
                point = (*chosen[:d], axis[pos + step], *chosen[d + 1 :])
                if point in scores:
                    neigh.append(scores[point])
    if not neigh:
        return NeighborStability(scores[chosen], 0, None, None, None)
    arr = np.array(neigh)
    return NeighborStability(
        scores[chosen], len(neigh), float(arr.mean()), float(arr.min()), float(np.mean(arr > 0))
    )
