from __future__ import annotations

from itertools import pairwise

import numpy as np
import pandas as pd
import pytest

from dualquant.common.deterministic import SeedRegistry
from dualquant.data.synthetic import RegimeSegment, regime_switching_bars
from dualquant.regimes.diagnostics import diagnose
from dualquant.regimes.hmm import (
    HMMFilter,
    HMMRegimeClassifier,
    filtered_posteriors,
    fit_gaussian_hmm,
    log_returns,
    smoothed_posteriors,
)
from dualquant.regimes.rules import RuleRegimeClassifier, RuleRegimeParams
from dualquant.strategies.signals import BarView, FlatBaseline, RegimeGated, TrendMomentum

SEGS = [
    RegimeSegment("LOW_VOL", 1500, 0.0005),
    RegimeSegment("HIGH_VOL", 1000, 0.002),
    RegimeSegment("LOW_VOL", 1500, 0.0005),
]


def data(seed: int = 3) -> tuple[pd.DataFrame, pd.Series]:
    return regime_switching_bars(
        SeedRegistry(seed), "t", start="2024-01-01", segments=SEGS, freq="1min", start_price=100.0
    )


def views(frame: pd.DataFrame) -> list[BarView]:
    return [BarView(r.open, r.high, r.low, r.close) for r in frame.itertuples()]


def labels(clf: object, frame: pd.DataFrame) -> list[str | None]:
    return [clf.update(b) for b in views(frame)]  # type: ignore[attr-defined]


def test_regime_data_is_synthetic_deterministic_and_labelled() -> None:
    bars, truth = data()
    again, _ = data()
    assert bars.attrs["synthetic"] and len(bars) == len(truth) == 4000
    pd.testing.assert_frame_equal(bars, again)
    assert list(truth.iloc[[0, 1500, 2500]]) == ["LOW_VOL", "HIGH_VOL", "LOW_VOL"]
    assert (bars.high >= bars[["open", "close"]].max(axis=1)).all()
    with pytest.raises(ValueError, match="positive"):
        regime_switching_bars(
            SeedRegistry(1),
            "x",
            start="2024",
            segments=[RegimeSegment("A", 0, 0.1)],
            freq="1min",
            start_price=1,
        )


def test_rule_regime_is_causal_and_confirmed() -> None:
    bars, _ = data()
    cut = 2000
    full = labels(RuleRegimeClassifier(), bars)
    future_changed = bars.copy()
    future_changed.iloc[cut:, :4] *= 1.5  # rewrite the future only
    assert labels(RuleRegimeClassifier(), future_changed)[:cut] == full[:cut]
    assert full[0] is None and full[-1] is not None
    params = RuleRegimeParams(confirm_bars=7)
    seq = labels(RuleRegimeClassifier(params), bars)
    change_at = [i for i in range(1, len(seq)) if seq[i] != seq[i - 1] and seq[i - 1] is not None]
    assert all(b - a >= params.confirm_bars for a, b in pairwise(change_at))


@pytest.mark.parametrize(
    "bad",
    [{"fast": 50, "slow": 20}, {"trend_exit": 2.0}, {"vol_enter_q": 0.4}, {"confirm_bars": 0}],
)
def test_rule_params_validation(bad: dict[str, float]) -> None:
    with pytest.raises(ValueError):
        RuleRegimeParams(**bad)  # type: ignore[arg-type]


def test_hmm_fit_recovers_ordered_states_deterministically() -> None:
    bars, _ = data()
    x = log_returns(bars.close.to_numpy())
    p = fit_gaussian_hmm(x)
    assert p.variances[0] < p.variances[1] and p.converged
    ratio = np.sqrt(p.variances[1] / p.variances[0])
    assert 3.0 < ratio < 5.0  # generator ratio is 4
    assert p.digest() == fit_gaussian_hmm(x).digest()
    assert all(abs(sum(row) - 1) < 1e-9 for row in p.trans)


def test_hmm_filter_is_causal_but_smoother_is_not() -> None:
    bars, _ = data()
    x = log_returns(bars.close.to_numpy())
    p = fit_gaussian_hmm(x)
    cut = 1490  # just before the volatility jump
    altered = x.copy()
    altered[cut:] *= 0.1
    np.testing.assert_array_equal(filtered_posteriors(p, x)[:cut], filtered_posteriors(p, altered)[:cut])
    # negative control: the smoothed posterior at t uses the future and therefore changes
    assert not np.allclose(smoothed_posteriors(p, x)[:cut], smoothed_posteriors(p, altered)[:cut])


def test_hmm_rejects_bad_input_and_survives_outliers() -> None:
    with pytest.raises(ValueError):
        fit_gaussian_hmm(np.zeros(500))
    with pytest.raises(ValueError):
        fit_gaussian_hmm(np.ones(10))
    with pytest.raises(ValueError):
        fit_gaussian_hmm(np.array([np.nan] * 500))
    bars, _ = data()
    f = HMMFilter(fit_gaussian_hmm(log_returns(bars.close.to_numpy())))
    probs = f.update(50.0)  # absurd return: impossible under both states
    assert np.all(np.isfinite(probs)) and abs(probs.sum() - 1) < 1e-9


def test_hmm_classifier_detects_regimes() -> None:
    bars, truth = data()
    clf = HMMRegimeClassifier(fit_gaussian_hmm(log_returns(bars.close.to_numpy())))
    pred = [None if s is None else s.removeprefix("HMM_") for s in labels(clf, bars)]
    d = diagnose(pred, list(truth))
    assert d.agreement is not None and d.agreement > 0.95
    assert d.detected_changes == d.true_changes == 2


def test_diagnostics_on_hand_made_sequences() -> None:
    truth = ["A"] * 5 + ["B"] * 5
    pred = [None, "A", "A", "A", "A", "A", "A", "B", "B", "B"]
    d = diagnose(pred, truth)
    assert (d.switches, d.true_changes, d.detected_changes, d.mean_detection_delay_bars) == (1, 1, 1, 2)
    assert d.false_switches == 0 and d.agreement == pytest.approx(7 / 9)
    noisy = diagnose(["A", "B", "A", "A"], ["A"] * 4)
    assert noisy.switches == 2 and noisy.false_switches == 1
    empty = diagnose([None, None])
    assert empty.labelled == 0 and empty.mean_dwell_bars is None
    with pytest.raises(ValueError):
        diagnose(["A"], ["A", "B"])


class _Fixed:
    name = "fixed"

    def __init__(self, seq: list[str | None]) -> None:
        self.seq = iter(seq)

    def params(self) -> dict[str, float | int | bool]:
        return {}

    def update(self, bar: BarView) -> str | None:
        return next(self.seq)


def test_regime_gate_flattens_outside_allowed_states() -> None:
    bar = BarView(1, 1, 1, 1)

    class Long(FlatBaseline):
        def update(self, bar: BarView) -> int | None:
            return 1

    gated = RegimeGated(Long(), _Fixed([None, "OK", "NO", "OK"]), frozenset({"OK"}))
    assert [gated.update(bar) for _ in range(4)] == [None, 1, 0, 1]
    inner = TrendMomentum(2, 3)
    g = RegimeGated(inner, _Fixed(["NO"] * 5), frozenset({"OK"}))
    for _ in range(5):
        g.update(bar)
    assert inner.slow.value is not None  # inner state keeps updating while gated off
    with pytest.raises(ValueError):
        RegimeGated(Long(), _Fixed([]), frozenset())
