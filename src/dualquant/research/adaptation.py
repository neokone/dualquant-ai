"""Bounded, causal parameter adaptation across walk-forward folds (spec §12.3).

At fold ``k`` the policy sees only the training scores of fold ``k`` (computed on data that ends
before the fold's purge zone) and its own past choices. It switches away from the current
parameters only if the best training score beats the current one by ``hysteresis``, at most
``max_changes`` times, and never twice within ``cooldown_folds`` folds. Parameters outside the
locked search space cannot be chosen. Risk limits are not parameters: they are never passed in.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class AdaptationPolicy:
    hysteresis: float
    cooldown_folds: int = 1
    max_changes: int = 3

    def __post_init__(self) -> None:
        if self.hysteresis < 0 or self.cooldown_folds < 0 or self.max_changes < 0:
            raise ValueError("adaptation policy values must be non-negative")


@dataclass(frozen=True, slots=True)
class Selection:
    fold: int
    chosen: str
    best_in_train: str
    changed: bool
    reason: str


def select_per_fold(
    train_scores: Sequence[Mapping[str, float]], reference: str, policy: AdaptationPolicy
) -> list[Selection]:
    out: list[Selection] = []
    current, changes, last_change = reference, 0, None
    for k, scores in enumerate(train_scores):
        if reference not in scores:
            raise ValueError(f"fold {k}: reference parameters were not evaluated")
        cur_score = scores.get(current, float("-inf"))
        top = max(scores.values())
        # deterministic tie-break that never prefers a change over the current choice
        best = current if cur_score == top else min(k for k, v in scores.items() if v == top)
        cooling = last_change is not None and k - last_change <= policy.cooldown_folds
        if best == current:
            out.append(Selection(k, current, best, False, "current is best in train"))
        elif changes >= policy.max_changes:
            out.append(Selection(k, current, best, False, "max_changes reached"))
        elif cooling:
            out.append(Selection(k, current, best, False, "cooldown"))
        elif scores[best] - cur_score <= policy.hysteresis:
            out.append(Selection(k, current, best, False, "improvement within hysteresis"))
        else:
            current, changes, last_change = best, changes + 1, k
            out.append(Selection(k, current, best, True, "switched: train gain above hysteresis"))
    return out
