"""Audit du 02/11/2026 : micro-prix de Stoikov (2018) et GLFT recalibré comme hftbacktest."""

from __future__ import annotations

import math
from dataclasses import replace

import numpy as np

from dualquant.research import microprice_stoikov as mp
from dualquant.strategies.glft_quoter import SEC, GlftQuoter, QuoterParams, RollingIntensity


def _book(n: int, seed: int = 1) -> tuple[np.ndarray, ...]:
    """1-tick spread book where the mid tends to move towards the thinner side."""
    g = np.random.default_rng(seed)
    bid = np.empty(n)
    bid[0] = 1000.0
    qb, qa = g.uniform(1, 10, n), g.uniform(1, 10, n)
    for i in range(1, n):
        imb = qb[i - 1] / (qb[i - 1] + qa[i - 1])
        u = g.random()
        bid[i] = bid[i - 1] + (1.0 if u < 0.3 * imb else -1.0 if u < 0.3 * imb + 0.3 * (1 - imb) else 0.0)
    return bid, bid + 1.0, qb, qa


def test_g_est_impair_et_croissant_en_desequilibre() -> None:
    bid, ask, qb, qa = _book(60_000)
    m = mp.fit(bid, ask, qb, qa, 1.0, n_imb=6, n_spread=1)
    g = m.g
    assert np.allclose(g, -g[::-1], atol=1e-9)  # symétrisation du papier
    assert np.all(np.diff(g) > 0)  # plus d'acheteurs -> micro-prix plus haut
    assert abs(g[-1]) < 0.5  # reste dans le spread d'un tick


def test_le_prix_pondere_n_est_pas_le_micro_prix_de_stoikov() -> None:
    bid, ask, qb, qa = _book(60_000, seed=3)
    m = mp.fit(bid, ask, qb, qa, 1.0, n_imb=6, n_spread=1)
    imb = qb / (qb + qa)
    pondere = (bid * qa + ask * qb) / (qb + qa) - (bid + ask) / 2
    stoikov = m.adjustment(imb, ask - bid)
    assert not np.allclose(pondere, stoikov, atol=0.05)


def test_intensite_glissante_retrouve_a_et_k() -> None:
    g = np.random.default_rng(7)
    a_vrai, k_vrai, fen = 2.0, 0.5, 600.0
    ri = RollingIntensity(fen, 50)
    t = 0
    # temps d'arrivée Poisson ; profondeur exponentielle de taux k (lambda(d) = A e^{-k d})
    while t < fen * SEC:
        t += int(g.exponential(1 / a_vrai) * SEC)
        ri.add(t, g.exponential(1 / k_vrai))
    a, k = ri.fit()
    assert abs(k - k_vrai) / k_vrai < 0.2
    assert abs(math.log(a / a_vrai)) < 0.5


def test_skew_adj_reduit_le_decalage_d_inventaire() -> None:
    p = QuoterParams(gamma=0.1, a=0.5, k=0.3, sigma0=3.5, ofi_slope=0.0)
    q1 = GlftQuoter(p)
    q2 = GlftQuoter(replace(p, skew_adj=0.05))
    for q in (q1, q2):
        q.on_book(0, 1000, 1001, 5.0, 5.0)
    plein, reduit = q1.quote(1000, 1001, 3.0), q2.quote(1000, 1001, 3.0)
    assert plein.ask <= reduit.ask and plein.bid <= reduit.bid


def test_recalibrage_met_a_jour_a_k() -> None:
    p = QuoterParams(
        gamma=0.1, a=0.5, k=0.3, sigma0=3.5, ofi_slope=0.0, recalibrate=True, calib_min_trades=50
    )
    q = GlftQuoter(p)
    q.on_book(0, 1000, 1002, 5.0, 5.0)
    g = np.random.default_rng(11)
    t = 0
    for _ in range(3000):
        t += int(0.2 * SEC)
        q.on_trade(t, 1001 + (1 if g.random() < 0.5 else -1) * g.exponential(2.0))
    assert (q.a, q.k) != (0.5, 0.3)
    assert q.k > 0 and q.a > 0


def test_kept_move_share_flags_small_tick_assets() -> None:
    rng = np.random.default_rng(3)
    n = 5000
    steps = rng.choice([-3.0, -0.1, 0.0, 0.1, 3.0], n, p=[0.4, 0.05, 0.1, 0.05, 0.4])  # mostly 30 ticks
    mid = 100.0 + np.cumsum(steps)
    qb, qa = rng.uniform(1, 10, n), rng.uniform(1, 10, n)
    m = mp.fit(mid - 0.05, mid + 0.05, qb, qa, 0.1, n_imb=4, n_spread=1)
    assert 0.05 < m.kept_move_share < 0.2
