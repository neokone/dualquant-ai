"""Micro-price of Stoikov (2018), estimated from top-of-book data.

Source: S. Stoikov, "The micro-price: a high-frequency estimator of future prices",
Quantitative Finance 18(12), 2018, 1959-1966 (SSRN 2970694); reference code
github.com/sstoikov/microprice. The micro-price is the limit of expected future mid-prices
given the current imbalance I = Qb / (Qb + Qa) and spread S:

    P_micro = M + g(I, S),   g = lim G_i,   G_1 = (1 - Q)^-1 R1 K,   G_{i+1} = G_1 + B G_i,
    B = (1 - Q)^-1 T,

where, over one sampling step, Q[x, y] is the probability of moving from state x to state y
with no mid change, T[x, y] the probability of reaching y through a mid change, R1[x, j] the
probability of a mid change of K[j], and K the allowed mid changes in ticks. The data are
symmetrised (I -> 1 - I, dM -> -dM) as in the paper, so g is odd around I = 1/2.

This is NOT the size-weighted mid (bid * Qa + ask * Qb) / (Qa + Qb) that
``research.microstructure.micro_price`` returns and that circulates under the name
« micro-prix »: Stoikov shows that weighted mid is a noisy, biased predictor (§2 of the paper).

Scope (paper §1 and §4: large-tick stocks, spread almost always one tick, mid moves of half a
tick or one tick). Measured 2026-11-02 on BTC-USDT (docs/research/AUDIT_CODE_2026-11-02.md §4):
BTC is a small-tick asset, only 5 % (OKX) and 9 % (Binance) of 100 ms mid changes are within
one tick, so the model drops most moves and loses to the weighted mid out of sample.
``kept_move_share`` reports this; do not use g when it is below 0.5.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

K_DEFAULT = (-1.0, -0.5, 0.5, 1.0)  # mid changes in ticks considered by the paper


@dataclass(frozen=True, slots=True)
class MicroPriceModel:
    n_imb: int
    n_spread: int
    k: np.ndarray  # allowed mid changes, ticks
    g: np.ndarray  # adjustment per state (index = spread_state * n_imb + imb_bucket), ticks
    counts: np.ndarray  # observations per state
    kept_move_share: float  # share of mid changes inside K; low = small-tick asset, model not valid

    def adjustment(self, imbalance: np.ndarray, spread_ticks: np.ndarray) -> np.ndarray:
        """g(I, S) in ticks; NaN for spreads outside the fitted states."""
        x = _state(imbalance, spread_ticks, self.n_imb, self.n_spread)
        out = np.full(len(x), np.nan)
        ok = x >= 0
        out[ok] = self.g[x[ok]]
        return out


def _state(imbalance: np.ndarray, spread_ticks: np.ndarray, n_imb: int, n_spread: int) -> np.ndarray:
    b = np.clip((np.asarray(imbalance, float) * n_imb).astype(int), 0, n_imb - 1)
    s = np.rint(np.asarray(spread_ticks, float)).astype(int)
    ok = (s >= 1) & (s <= n_spread)
    return np.where(ok, (s - 1) * n_imb + b, -1)


def fit(
    bid: np.ndarray,
    ask: np.ndarray,
    bid_qty: np.ndarray,
    ask_qty: np.ndarray,
    tick: float,
    *,
    n_imb: int = 10,
    n_spread: int = 2,
    k: tuple[float, ...] = K_DEFAULT,
    iterations: int = 6,
) -> MicroPriceModel:
    """Fit g on quotes sampled on a regular clock (one row per step, causal use is the caller's)."""
    bid, ask = np.asarray(bid, float), np.asarray(ask, float)
    qb, qa = np.asarray(bid_qty, float), np.asarray(ask_qty, float)
    mid = (bid + ask) / 2
    imb = qb / (qb + qa)
    spr = (ask - bid) / tick
    x0 = _state(imb[:-1], spr[:-1], n_imb, n_spread)
    x1 = _state(imb[1:], spr[1:], n_imb, n_spread)
    dm = np.rint((mid[1:] - mid[:-1]) / tick * 2) / 2  # half-tick grid
    kk = np.asarray(k, float)
    moved = (x0 >= 0) & (dm != 0)
    keep = (x0 >= 0) & (x1 >= 0) & ((dm == 0) | np.isin(dm, kk))
    kept_move_share = float((keep & (dm != 0)).sum() / max(int(moved.sum()), 1))
    x0, x1, dm = x0[keep], x1[keep], dm[keep]

    # symmetrise: I -> 1 - I (bucket b -> n_imb - 1 - b), dM -> -dM
    def mirror(x: np.ndarray) -> np.ndarray:
        b = x % n_imb
        out: np.ndarray = x - b + (n_imb - 1 - b)
        return out

    x0 = np.r_[x0, mirror(x0)]
    x1 = np.r_[x1, mirror(x1)]
    dm = np.r_[dm, -dm]
    n = n_imb * n_spread
    tot = np.bincount(x0, minlength=n).astype(float)
    if (tot == 0).any():
        raise ValueError("some imbalance/spread states have no observation: use fewer buckets")
    move = dm != 0
    q = np.zeros((n, n))
    np.add.at(q, (x0[~move], x1[~move]), 1.0)
    t = np.zeros((n, n))
    np.add.at(t, (x0[move], x1[move]), 1.0)
    r1 = np.zeros((n, len(kk)))
    j = np.searchsorted(kk, dm[move])
    np.add.at(r1, (x0[move], j), 1.0)
    q, t, r1 = q / tot[:, None], t / tot[:, None], r1 / tot[:, None]
    if not move.any():
        raise ValueError("no mid change inside K: the asset is not large-tick, the model does not apply")
    inv = np.linalg.inv(np.eye(n) - q)
    g1 = inv @ (r1 @ kk)
    b = inv @ t
    g = g1.copy()
    for _ in range(iterations - 1):
        g = g1 + b @ g
    return MicroPriceModel(n_imb, n_spread, kk, g, tot, kept_move_share)
