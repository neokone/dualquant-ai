from __future__ import annotations

from decimal import Decimal

import numpy as np
import pytest

from dualquant.common.deterministic import SeedRegistry
from dualquant.common.errors import SystemFailure
from dualquant.data.synthetic import RegimeSegment, random_walk_bars, regime_switching_bars
from dualquant.engines.runner import _reconcile
from dualquant.regimes.hmm import HMMRegimeClassifier, fit_gaussian_hmm, log_returns
from dualquant.regimes.rules import TREND_STATES, RuleRegimeClassifier
from dualquant.statistics.bootstrap import bootstrap_ci, stationary_indices
from dualquant.statistics.leakage import probe_causality
from dualquant.statistics.overfitting import (
    deflated_sharpe,
    expected_max_sharpe,
    neighbor_stability,
    pbo_cscv,
    probabilistic_sharpe,
    sharpe_per_period,
)
from dualquant.strategies.catalog import CATALOG
from dualquant.strategies.signals import BarView, RegimeGated, TrendMomentum

RNG = np.random.default_rng(11)


def test_sharpe_and_psr() -> None:
    assert sharpe_per_period(np.zeros(10)) == 0.0
    skilled = RNG.normal(0.2, 1.0, 2000)
    assert probabilistic_sharpe(skilled) > 0.99
    noise = RNG.normal(0.0, 1.0, 2000)
    assert 0.01 < probabilistic_sharpe(noise) < 0.99
    assert probabilistic_sharpe(skilled, sr_benchmark=1.0) < 0.01
    with pytest.raises(ValueError):
        sharpe_per_period(np.ones(1))


def test_expected_max_sharpe_matches_monte_carlo() -> None:
    assert expected_max_sharpe(1, 1.0) == 0.0
    mc = RNG.normal(size=(20_000, 100)).max(axis=1).mean()  # E[max of 100 N(0,1)] ~ 2.51
    assert expected_max_sharpe(100, 1.0) == pytest.approx(mc, abs=0.05)
    assert expected_max_sharpe(1000, 1.0) > expected_max_sharpe(100, 1.0)
    with pytest.raises(ValueError):
        expected_max_sharpe(0, 1.0)


def test_deflated_sharpe_penalises_selection_from_noise() -> None:
    trials = RNG.normal(0.0, 1.0, (1000, 50))
    srs = [sharpe_per_period(trials[:, j]) for j in range(50)]
    best = trials[:, int(np.argmax(srs))]
    naive = probabilistic_sharpe(best)
    d = deflated_sharpe(best, srs)
    assert d.dsr < naive and d.dsr < 0.95 and d.benchmark_sharpe > 0
    skilled = RNG.normal(0.3, 1.0, 1000)
    assert deflated_sharpe(skilled, [*srs[:49], sharpe_per_period(skilled)]).dsr > 0.95
    assert deflated_sharpe(best, srs, n_trials=500).benchmark_sharpe > d.benchmark_sharpe
    with pytest.raises(ValueError):
        deflated_sharpe(best, srs, n_trials=10)


def test_pbo_noise_vs_dominant_strategy() -> None:
    # one noise realisation can give any PBO; over realisations it centres on 0.5
    runs = [pbo_cscv(np.random.default_rng(s).normal(size=(1000, 20)), n_splits=10) for s in range(16)]
    assert runs[0].n_combinations == 252 and 0.4 < np.mean([r.pbo for r in runs]) < 0.65
    noise = RNG.normal(0.0, 1.0, (2000, 20))
    skilled = noise.copy()
    skilled[:, 3] += 0.3
    s = pbo_cscv(skilled, n_splits=10)
    assert s.pbo < 0.05 and s.prob_oos_loss == 0.0
    with pytest.raises(ValueError):
        pbo_cscv(noise, n_splits=5)
    with pytest.raises(ValueError):
        pbo_cscv(noise[:, :1])


def test_pbo_excludes_combinations_without_a_ranking() -> None:
    # strategies that stop trading (risk halt) are flat afterwards: halves with no ranking
    halted = RNG.normal(0.0, 1.0, (1000, 5))
    halted[100:] = 0.0  # every configuration flat after the first block
    s = pbo_cscv(halted, n_splits=10)
    assert s.n_combinations == 252 and s.n_degenerate == 252 and s.pbo is None
    partly = RNG.normal(0.0, 1.0, (1000, 5))
    partly[500:] = 0.0  # only the all-early and all-late halves lack a ranking
    p = pbo_cscv(partly, n_splits=10)
    assert p.n_degenerate == 2 and p.pbo is not None
    assert pbo_cscv(RNG.normal(size=(1000, 5)), n_splits=10).n_degenerate == 0


def test_neighbor_stability() -> None:
    axes = [(1, 2, 3), (10, 20)]
    scores = {(a, b): float(a) - b / 10 for a in axes[0] for b in axes[1]}
    ns = neighbor_stability(scores, (2, 10), axes)
    assert ns.neighbors == 3 and ns.neighbor_min == pytest.approx(0.0) and ns.chosen_score == 1.0
    assert neighbor_stability({(1,): 1.0}, (1,), [(1,)]).neighbors == 0
    with pytest.raises(ValueError):
        neighbor_stability(scores, (9, 9), axes)


def test_stationary_bootstrap() -> None:
    idx = stationary_indices(1000, 10, np.random.default_rng(1))
    assert idx.min() >= 0 and idx.max() < 1000
    np.testing.assert_array_equal(idx, stationary_indices(1000, 10, np.random.default_rng(1)))
    steps = np.diff(idx)
    assert np.mean((steps == 1) | (steps == -999)) > 0.8  # mostly contiguous blocks
    x = RNG.normal(0.5, 1.0, 1000)
    ci = bootstrap_ci(x, np.mean, np.random.default_rng(2), n_boot=500)
    assert ci.low < 0.5 < ci.high and ci.low > 0 and ci.low < ci.point < ci.high
    with pytest.raises(ValueError):
        bootstrap_ci(x[:5], np.mean, np.random.default_rng(2))


class PeekingSignal:
    """Deliberately leaky: trades on the sign of the *next* close (positive control)."""

    def __init__(self, closes: np.ndarray) -> None:
        self.closes, self.t = closes, 0

    def update(self, bar: BarView) -> int | None:
        t, self.t = self.t, self.t + 1
        return None if t + 1 >= len(self.closes) else int(np.sign(self.closes[t + 1] - bar.close))


class FullSampleZ:
    """Deliberately leaky: z-score against the mean of the *whole* series."""

    def __init__(self, closes: np.ndarray) -> None:
        self.mean = float(closes.mean())

    def update(self, bar: BarView) -> int | None:
        return 1 if bar.close > self.mean else -1


def test_leakage_probe_negative_and_positive_controls() -> None:
    bars = random_walk_bars(
        SeedRegistry(5),
        "leak",
        start="2024-01-01",
        periods=1200,
        freq="1min",
        start_price=100.0,
        vol_per_bar=0.001,
    )
    cuts = [300, 700, 1100]
    for name, entry in CATALOG.items():
        assert probe_causality(lambda _f, e=entry: e.make_signal(), bars, cuts) == [], name
    assert probe_causality(lambda _f: RuleRegimeClassifier(), bars, cuts) == []
    assert (
        probe_causality(
            lambda _f: RegimeGated(TrendMomentum(10, 30), RuleRegimeClassifier(), TREND_STATES), bars, cuts
        )
        == []
    )
    regime, _ = regime_switching_bars(
        SeedRegistry(5),
        "leak2",
        start="2024-01-01",
        segments=[RegimeSegment("A", 1200, 0.001)],
        freq="1min",
        start_price=100.0,
    )
    params = fit_gaussian_hmm(log_returns(regime.close.to_numpy()[:600]))
    assert probe_causality(lambda _f: HMMRegimeClassifier(params), regime, cuts) == []
    # positive control: the probe must catch a model that reads the future
    found = probe_causality(lambda f: PeekingSignal(f.close.to_numpy()), bars, cuts)
    assert {f.cut for f in found} == set(cuts) and all(f.first_difference == f.cut - 1 for f in found)
    assert {f.cut for f in found if f.future == "mirrored"} == set(cuts)  # mirroring always flips
    # positive control 2: full-sample normalisation, a classic leak
    leaks = probe_causality(lambda f: FullSampleZ(f.close.to_numpy()), bars, cuts)
    assert {f.cut for f in leaks} == set(cuts)


def test_ledger_reconciliation_fails_closed() -> None:
    _reconcile(Decimal("0.0000000050"), Decimal(1), Decimal(1), Decimal(20))
    with pytest.raises(SystemFailure, match="LEDGER_MISMATCH"):
        _reconcile(Decimal("0.01"), Decimal(1), Decimal(1), Decimal(20))
    with pytest.raises(SystemFailure, match="FEE_MISMATCH"):
        _reconcile(Decimal(0), Decimal(1), Decimal(2), Decimal(20))
