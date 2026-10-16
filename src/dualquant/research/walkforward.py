"""Walk-forward plans with purge and a locked final holdout (spec §11.3, §12.3).

Layout over ``n`` chronologically ordered bars::

    [ train_0 ][purge][ test_0 ][ test_1 ] ... [ test_k ][purge][ holdout ]

- each test window is preceded by ``purge`` bars that belong to neither train nor test, so a
  position or an indicator window opened at the end of training cannot reach the test window;
- training is anchored (expanding from bar 0) or rolling (``min_train`` bars);
- the final holdout is never part of any fold. It is exposed only as a slice for the final,
  once-only evaluation; selection code receives folds, never the holdout.
In walk-forward, training always precedes testing, so an embargo after the test window has no
effect and is not offered; purged k-fold CV (where it matters) belongs to Phase 7.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from dualquant.common.errors import ConfigurationError


@dataclass(frozen=True, slots=True)
class Fold:
    index: int
    train: slice
    test: slice


@dataclass(frozen=True, slots=True)
class WalkForwardPlan:
    n: int
    purge: int
    anchored: bool
    folds: tuple[Fold, ...]
    holdout: slice

    def digest(self) -> str:
        body = [self.n, self.purge, self.anchored, self.holdout.start, self.holdout.stop]
        body += [[f.train.start, f.train.stop, f.test.start, f.test.stop] for f in self.folds]
        return hashlib.sha256(json.dumps(body).encode()).hexdigest()[:16]

    def check(self) -> None:
        """Re-verify every separation invariant; raises on any overlap."""
        last_stop = None
        for f in self.folds:
            if not (0 <= f.train.start < f.train.stop and f.train.stop + self.purge <= f.test.start):
                raise ConfigurationError("WF_LEAK", f"fold {f.index}: train/test separation broken")
            if f.test.stop <= f.test.start:
                raise ConfigurationError("WF_EMPTY", f"fold {f.index}: empty test window")
            if last_stop is not None and f.test.start < last_stop:
                raise ConfigurationError("WF_OVERLAP", f"fold {f.index}: test windows overlap")
            last_stop = f.test.stop
        if last_stop is not None and last_stop + self.purge > self.holdout.start:
            raise ConfigurationError("WF_HOLDOUT_LEAK", "a test window reaches the holdout purge zone")
        if self.holdout.stop != self.n or self.holdout.start >= self.n:
            raise ConfigurationError("WF_HOLDOUT", "holdout must be the non-empty tail of the data")


def walk_forward_plan(
    n: int,
    *,
    n_folds: int,
    min_train: int,
    purge: int,
    holdout_fraction: float,
    anchored: bool = True,
) -> WalkForwardPlan:
    if n_folds < 1 or min_train < 1 or purge < 0:
        raise ConfigurationError("WF_PARAMS", "n_folds >= 1, min_train >= 1, purge >= 0 required")
    if not 0 < holdout_fraction < 0.5:
        raise ConfigurationError("WF_PARAMS", "holdout_fraction must be in (0, 0.5)")
    holdout_size = max(1, round(n * holdout_fraction))
    holdout_start = n - holdout_size
    test_region_start = min_train + purge
    test_region_stop = holdout_start - purge
    test_size = (test_region_stop - test_region_start) // n_folds
    if test_size < 1:
        raise ConfigurationError("WF_TOO_SHORT", f"{n} bars cannot hold {n_folds} folds with these sizes")
    folds = []
    for k in range(n_folds):
        test_start = test_region_start + k * test_size
        train_stop = test_start - purge
        train_start = 0 if anchored else train_stop - min_train
        folds.append(Fold(k, slice(train_start, train_stop), slice(test_start, test_start + test_size)))
    plan = WalkForwardPlan(n, purge, anchored, tuple(folds), slice(holdout_start, n))
    plan.check()
    return plan
