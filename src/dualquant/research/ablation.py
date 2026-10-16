"""Ablation gate for walk-forward results (spec §12.2, §23 Phase 6).

A component (an optimiser, a regime filter, ...) is ENABLED only if, on real data, its summed
out-of-sample net PnL over the walk-forward test folds beats both the reference it modifies and
the best baseline under every required cost scenario, it wins at least ``min_fold_win_rate`` of
the folds against the reference, and it has enough trades. Otherwise it is DISABLED, with
reasons. Synthetic data always yields DISABLED / SOFTWARE_TEST_ONLY.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from enum import StrEnum

from dualquant.research.registry import REQUIRED_OOS_SCENARIOS, Split, Trial, Verdict
from dualquant.statistics.metrics import MIN_TRADES_FOR_STATS


class ComponentDecision(StrEnum):
    ENABLED = "ENABLED"
    DISABLED = "DISABLED"


@dataclass(frozen=True, slots=True)
class ScenarioComparison:
    scenario: str
    component_net: float
    reference_net: float
    best_baseline: str
    best_baseline_net: float
    folds_won: int
    folds: int
    trades: int


@dataclass(frozen=True, slots=True)
class AblationResult:
    component: str
    reference: str
    engine_id: str
    decision: ComponentDecision
    verdict: Verdict
    comparisons: tuple[ScenarioComparison, ...]
    reasons: tuple[str, ...]


def _by_fold(trials: list[Trial], strategy: str, engine_id: str, scenario: str) -> dict[int, Trial]:
    out: dict[int, Trial] = {}
    for t in trials:
        if (
            t.strategy == strategy
            and t.engine_id == engine_id
            and t.scenario == scenario
            and t.split is Split.OUT_OF_SAMPLE
            and t.fold is not None
        ):
            if t.fold in out:
                raise ValueError(f"duplicate OOS trial for {strategy}/{scenario}/fold {t.fold}")
            out[t.fold] = t
    return out


def ablate(
    component: str,
    reference: str,
    engine_id: str,
    trials: list[Trial],
    baselines: tuple[str, ...],
    *,
    min_fold_win_rate: float = 0.5,
) -> AblationResult:
    reasons: list[str] = []
    comparisons: list[ScenarioComparison] = []
    ok = True
    synthetic = False
    for scenario in REQUIRED_OOS_SCENARIOS:
        comp = _by_fold(trials, component, engine_id, scenario)
        ref = _by_fold(trials, reference, engine_id, scenario)
        bases = {b: _by_fold(trials, b, engine_id, scenario) for b in baselines}
        folds = sorted(comp)
        if not folds or set(folds) != set(ref) or any(set(folds) != set(v) for v in bases.values()):
            reasons.append(f"{scenario}: folds missing or misaligned between component/reference/baselines")
            ok = False
            continue
        synthetic |= any(t.synthetic for d in (comp, ref, *bases.values()) for t in d.values())
        base_totals = defaultdict(float, {b: sum(t.net_pnl for t in v.values()) for b, v in bases.items()})
        best = max(sorted(base_totals), key=lambda b: base_totals[b])
        c = ScenarioComparison(
            scenario=scenario,
            component_net=sum(comp[f].net_pnl for f in folds),
            reference_net=sum(ref[f].net_pnl for f in folds),
            best_baseline=best,
            best_baseline_net=base_totals[best],
            folds_won=sum(1 for f in folds if comp[f].net_pnl > ref[f].net_pnl),
            folds=len(folds),
            trades=sum(comp[f].trades for f in folds),
        )
        comparisons.append(c)
        if c.component_net <= c.reference_net:
            reasons.append(f"{scenario}: OOS {c.component_net:.6f} <= reference {c.reference_net:.6f}")
            ok = False
        if c.component_net <= c.best_baseline_net:
            reasons.append(f"{scenario}: OOS {c.component_net:.6f} <= {best} {c.best_baseline_net:.6f}")
            ok = False
        if c.folds_won < min_fold_win_rate * c.folds:
            reasons.append(f"{scenario}: wins {c.folds_won}/{c.folds} folds vs reference")
            ok = False
        if c.trades < MIN_TRADES_FOR_STATS:
            reasons.append(f"{scenario}: {c.trades} OOS trades < {MIN_TRADES_FOR_STATS}")
            ok = False
    if synthetic:
        verdict, decision = Verdict.SOFTWARE_TEST_ONLY, ComponentDecision.DISABLED
        reasons.insert(0, "synthetic data: component stays disabled")
    elif ok:
        verdict, decision = Verdict.ACCEPTED_FOR_NEXT_PHASE, ComponentDecision.ENABLED
        reasons.append("adds value OOS under DEGRADED and STRESS")
    else:
        verdict, decision = Verdict.REJECTED, ComponentDecision.DISABLED
    return AblationResult(
        component, reference, engine_id, decision, verdict, tuple(comparisons), tuple(reasons)
    )
