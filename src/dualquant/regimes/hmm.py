"""Gaussian hidden Markov model with *filtered* (causal) inference (spec §11.1).

Implemented in NumPy rather than through a third-party HMM package: the model is small, and the
spec requires checking maintenance before adopting a modelling library (see
docs/research/TECHNICAL_RESEARCH.md). Conventions:
- parameters are estimated by Baum-Welch on a training window only, with a deterministic
  quantile initialisation; states are re-ordered by variance so state 0 is the calmest;
- decisions use ``HMMFilter`` / ``HMMRegimeClassifier``: the probability at ``t`` uses
  observations up to ``t`` only;
- ``smoothed_posteriors`` uses the whole sequence, including the future. It is NON-CAUSAL and
  exists only for diagnostics and leakage tests; no decision path may call it.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass

import numpy as np

from dualquant.strategies.signals import BarView

_LOG_2PI = math.log(2 * math.pi)


@dataclass(frozen=True, slots=True)
class GaussianHMMParams:
    start: tuple[float, ...]
    trans: tuple[tuple[float, ...], ...]
    means: tuple[float, ...]
    variances: tuple[float, ...]
    log_likelihood: float
    iterations: int
    converged: bool
    n_obs: int

    @property
    def n_states(self) -> int:
        return len(self.means)

    def digest(self) -> str:
        body = json.dumps([self.start, self.trans, self.means, self.variances], sort_keys=True)
        return hashlib.sha256(body.encode()).hexdigest()[:16]


def _emissions(x: np.ndarray, means: np.ndarray, var: np.ndarray) -> np.ndarray:
    return np.asarray(np.exp(-0.5 * (_LOG_2PI + np.log(var) + (x[:, None] - means) ** 2 / var)))


def _forward(
    x: np.ndarray, start: np.ndarray, trans: np.ndarray, means: np.ndarray, var: np.ndarray
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    b = _emissions(x, means, var)
    alpha = np.empty_like(b)
    scale = np.empty(len(x))
    a = start * b[0]
    for t in range(len(x)):
        if t:
            a = (alpha[t - 1] @ trans) * b[t]
        c = a.sum()
        if not c > 0 or not math.isfinite(c):
            raise FloatingPointError("HMM forward pass underflow: observation impossible under model")
        alpha[t], scale[t] = a / c, c
    return alpha, scale, b


def _backward(b: np.ndarray, trans: np.ndarray, scale: np.ndarray) -> np.ndarray:
    beta = np.ones_like(b)
    for t in range(len(b) - 2, -1, -1):
        beta[t] = trans @ (b[t + 1] * beta[t + 1]) / scale[t + 1]
    return beta


def fit_gaussian_hmm(
    x: np.ndarray,
    n_states: int = 2,
    *,
    max_iter: int = 100,
    tol: float = 1e-7,
    min_variance_fraction: float = 1e-3,
) -> GaussianHMMParams:
    x = np.asarray(x, dtype=float)
    if n_states < 2 or len(x) < 50 * n_states:
        raise ValueError("need n_states >= 2 and at least 50 observations per state")
    if not np.all(np.isfinite(x)):
        raise ValueError("observations must be finite")
    total_var = float(x.var())
    if total_var <= 0:
        raise ValueError("observations have zero variance")
    floor = total_var * min_variance_fraction
    # deterministic init: split by |x - median| quantiles so states differ by dispersion
    order = np.argsort(np.abs(x - np.median(x)), kind="stable")
    chunks = np.array_split(order, n_states)
    means = np.array([x[c].mean() for c in chunks])
    var = np.maximum(np.array([x[c].var() for c in chunks]), floor)
    trans = np.full((n_states, n_states), 0.05 / (n_states - 1))
    np.fill_diagonal(trans, 0.95)
    start = np.full(n_states, 1.0 / n_states)
    prev_ll, converged, it = -math.inf, False, 0
    for it in range(1, max_iter + 1):  # noqa: B007 (iteration count is reported)
        alpha, scale, b = _forward(x, start, trans, means, var)
        ll = float(np.log(scale).sum())
        beta = _backward(b, trans, scale)
        gamma = alpha * beta
        gamma /= gamma.sum(axis=1, keepdims=True)
        xi = (alpha[:-1, :, None] * trans[None] * (b[1:] * beta[1:])[:, None, :]) / scale[1:, None, None]
        start = gamma[0]
        trans = xi.sum(axis=0)
        trans /= trans.sum(axis=1, keepdims=True)
        w = gamma.sum(axis=0)
        means = (gamma * x[:, None]).sum(axis=0) / w
        var = np.maximum((gamma * (x[:, None] - means) ** 2).sum(axis=0) / w, floor)
        if abs(ll - prev_ll) <= tol * max(1.0, abs(ll)):
            converged = True
            break
        prev_ll = ll
    _, scale, _ = _forward(x, start, trans, means, var)
    perm = np.argsort(var, kind="stable")
    return GaussianHMMParams(
        start=tuple(float(v) for v in start[perm]),
        trans=tuple(tuple(float(v) for v in row[perm]) for row in trans[perm]),
        means=tuple(float(v) for v in means[perm]),
        variances=tuple(float(v) for v in var[perm]),
        log_likelihood=float(np.log(scale).sum()),
        iterations=it,
        converged=converged,
        n_obs=len(x),
    )


class HMMFilter:
    """Online forward filter: ``update(x_t)`` returns P(state_t | x_1..x_t)."""

    def __init__(self, params: GaussianHMMParams) -> None:
        self.params = params
        self._start = np.array(params.start)
        self._trans = np.array(params.trans)
        self._means = np.array(params.means)
        self._var = np.array(params.variances)
        self._alpha: np.ndarray | None = None

    def update(self, x: float) -> np.ndarray:
        if not math.isfinite(x):
            raise ValueError("non-finite observation")
        b = _emissions(np.array([x]), self._means, self._var)[0]
        prior = self._start if self._alpha is None else self._alpha @ self._trans
        a = prior * b
        c = a.sum()
        # an observation impossible under every state (extreme outlier) keeps the prior instead
        # of producing NaN; the classifier's hysteresis then decides
        self._alpha = a / c if c > 0 and math.isfinite(c) else prior
        return self._alpha.copy()


def filtered_posteriors(params: GaussianHMMParams, x: np.ndarray) -> np.ndarray:
    f = HMMFilter(params)
    return np.array([f.update(float(v)) for v in x])


def smoothed_posteriors(params: GaussianHMMParams, x: np.ndarray) -> np.ndarray:
    """NON-CAUSAL: P(state_t | x_1..x_T) uses future observations. Diagnostics/tests only."""
    x = np.asarray(x, dtype=float)
    start, trans = np.array(params.start), np.array(params.trans)
    means, var = np.array(params.means), np.array(params.variances)
    alpha, scale, b = _forward(x, start, trans, means, var)
    beta = _backward(b, trans, scale)
    g = alpha * beta
    return np.asarray(g / g.sum(axis=1, keepdims=True))


class HMMRegimeClassifier:
    """Two-state volatility regime from 1-bar log returns, with probability hysteresis."""

    name = "hmm_regime"

    def __init__(self, params: GaussianHMMParams, enter: float = 0.7, exit_: float = 0.3) -> None:
        if params.n_states != 2:
            raise ValueError("HMMRegimeClassifier expects a 2-state model")
        if not 0 < exit_ <= enter < 1:
            raise ValueError("require 0 < exit <= enter < 1")
        self.filter = HMMFilter(params)
        self.enter, self.exit = enter, exit_
        self._prev_close: float | None = None
        self._high: bool | None = None

    def params(self) -> dict[str, float | int | bool]:
        return {"hmm_enter": self.enter, "hmm_exit": self.exit}

    def update(self, bar: BarView) -> str | None:
        if not math.isfinite(bar.close) or bar.close <= 0:
            raise ValueError("invalid bar")
        prev, self._prev_close = self._prev_close, bar.close
        if prev is None:
            return None
        p_high = float(self.filter.update(math.log(bar.close / prev))[1])
        if self._high is None:
            self._high = p_high >= 0.5
        elif self._high and p_high < self.exit:
            self._high = False
        elif not self._high and p_high > self.enter:
            self._high = True
        return "HMM_HIGH_VOL" if self._high else "HMM_LOW_VOL"


def log_returns(close: np.ndarray) -> np.ndarray:
    close = np.asarray(close, dtype=float)
    if np.any(close <= 0) or not np.all(np.isfinite(close)):
        raise ValueError("closes must be positive and finite")
    return np.diff(np.log(close))
