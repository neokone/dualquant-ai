from __future__ import annotations

import shutil
from dataclasses import replace
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from dualquant.common.errors import ConfigurationError, StorageError
from dualquant.research.ablation import ComponentDecision, ablate
from dualquant.research.adaptation import AdaptationPolicy, select_per_fold
from dualquant.research.guards import MANIFEST, guard_mismatches, read_manifest, require_guards_intact
from dualquant.research.registry import Split, TrialRegistry, Verdict, load_hypotheses
from dualquant.research.search import SearchSpace, param_key
from dualquant.research.walkforward import Fold, walk_forward_plan
from tests.conftest import ROOT
from tests.unit.test_registry import BASE


@given(
    n=st.integers(500, 20_000),
    n_folds=st.integers(1, 6),
    min_train=st.integers(50, 3000),
    purge=st.integers(0, 300),
    holdout=st.floats(0.05, 0.3),
    anchored=st.booleans(),
)
def test_walk_forward_invariants(
    n: int, n_folds: int, min_train: int, purge: int, holdout: float, anchored: bool
) -> None:
    try:
        plan = walk_forward_plan(
            n, n_folds=n_folds, min_train=min_train, purge=purge, holdout_fraction=holdout, anchored=anchored
        )
    except ConfigurationError as exc:
        assert exc.code == "WF_TOO_SHORT"
        return
    assert plan.holdout.stop == n and len(plan.folds) == n_folds
    prev = None
    for f in plan.folds:
        assert f.train.stop + purge <= f.test.start < f.test.stop
        assert f.test.stop + purge <= plan.holdout.start
        assert (f.train.start == 0) if anchored else (f.train.stop - f.train.start == min_train)
        if prev is not None:
            assert f.test.start >= prev.test.stop
        prev = f


def test_walk_forward_rejects_bad_plans() -> None:
    with pytest.raises(ConfigurationError, match="WF_TOO_SHORT"):
        walk_forward_plan(100, n_folds=5, min_train=90, purge=5, holdout_fraction=0.1)
    with pytest.raises(ConfigurationError, match="WF_PARAMS"):
        walk_forward_plan(1000, n_folds=2, min_train=100, purge=0, holdout_fraction=0.6)
    plan = walk_forward_plan(1000, n_folds=2, min_train=200, purge=10, holdout_fraction=0.1)
    leaky = replace(plan, folds=(Fold(0, slice(0, 300), slice(305, 400)),))
    with pytest.raises(ConfigurationError, match="WF_LEAK"):
        leaky.check()
    assert (
        plan.digest()
        == walk_forward_plan(1000, n_folds=2, min_train=200, purge=10, holdout_fraction=0.1).digest()
    )


def test_search_space_is_finite_and_versioned() -> None:
    s = SearchSpace(name="x_y", version=1, hypothesis_id="H-X", grid={"b": (2, 1), "a": (True,)})
    assert s.combinations() == [{"a": True, "b": 2}, {"a": True, "b": 1}]
    assert s.combinations(lambda c: c["b"] == 1) == [{"a": True, "b": 1}]
    assert s.digest() != s.model_copy(update={"version": 2}).digest()
    with pytest.raises(ValueError, match="max_combinations"):
        SearchSpace(
            name="big", version=1, hypothesis_id="H", grid={"a": tuple(range(9)), "b": tuple(range(9))}
        )
    with pytest.raises(ValueError, match="duplicates"):
        SearchSpace(name="dup", version=1, hypothesis_id="H", grid={"a": (1, 1)})
    assert param_key({"b": 1, "a": 2}) == '{"a": 2, "b": 1}'


def test_adaptation_hysteresis_cooldown_and_cap() -> None:
    ref, other, third = "ref", "other", "third"
    scores = [
        {ref: 0.0, other: 0.1},  # within hysteresis
        {ref: 0.0, other: 1.0},  # switch
        {ref: 0.0, other: 0.0, third: 5.0},  # cooldown
        {ref: 0.0, other: 0.0, third: 5.0},  # switch (2nd change)
        {ref: 9.0, other: 0.0, third: 0.0},  # cap reached
    ]
    sel = select_per_fold(scores, ref, AdaptationPolicy(hysteresis=0.5, cooldown_folds=1, max_changes=2))
    assert [s.chosen for s in sel] == [ref, other, other, third, third]
    assert sel[0].reason == "improvement within hysteresis"
    assert sel[2].reason == "cooldown" and sel[4].reason == "max_changes reached"
    ties = select_per_fold([{"z": 1.0, ref: 1.0}], ref, AdaptationPolicy(hysteresis=0.0))
    assert ties[0].chosen == ref and ties[0].best_in_train == ref
    with pytest.raises(ValueError, match="reference"):
        select_per_fold([{other: 1.0}], ref, AdaptationPolicy(hysteresis=0.0))
    with pytest.raises(ValueError):
        AdaptationPolicy(hysteresis=-1)


def test_plan_reservation_charges_budget_before_execution(tmp_path: Path) -> None:
    from dualquant.common.events import EngineId
    from dualquant.engines.runner import run_engine
    from tests.engines_helpers import run_spec

    hyps = load_hypotheses(ROOT / "research/hypotheses")
    hyps = {k: v.model_copy(update={"max_trials": 3}) for k, v in hyps.items()}
    reg = TrialRegistry(tmp_path / "r.jsonl", hyps)
    reg.reserve("H-TREND_EMA", "p1", 2, "two trials")
    assert reg.charged("H-TREND_EMA") == 2
    with pytest.raises(StorageError, match="TRIAL_BUDGET_EXHAUSTED"):
        reg.reserve("H-TREND_EMA", "p2", 2, "over budget")
    with pytest.raises(StorageError, match="PLAN_DUPLICATE"):
        reg.reserve("H-TREND_EMA", "p1", 1, "same plan")
    report = run_engine(run_spec(EngineId.ENGINE_A_CRYPTO, periods=200))
    kw = {"family": "T", "split": Split.IN_SAMPLE, "report": report}
    for i in range(2):
        reg.record("H-TREND_EMA", "s", params={"i": i}, plan_digest="p1", fold=i, **kw)  # type: ignore[arg-type]
    with pytest.raises(StorageError, match="PLAN_EXHAUSTED"):
        reg.record("H-TREND_EMA", "s", params={"i": 3}, plan_digest="p1", **kw)  # type: ignore[arg-type]
    with pytest.raises(StorageError, match="PLAN_UNKNOWN"):
        reg.record("H-TREND_EMA", "s", params={}, plan_digest="nope", **kw)  # type: ignore[arg-type]
    reg.record("H-TREND_EMA", "s", params={"x": 1}, **kw)  # type: ignore[arg-type]
    assert (
        reg.charged("H-TREND_EMA") == 3
    )  # 2 reserved + 1 unplanned; executed planned trials not double counted
    with pytest.raises(StorageError, match="TRIAL_BUDGET_EXHAUSTED"):
        reg.record("H-TREND_EMA", "s", params={"x": 2}, **kw)  # type: ignore[arg-type]
    assert [t.fold for t in reg.trials()] == [0, 1, None]


def _fold_trials(component_nets: list[float], ref_nets: list[float], synthetic: bool = False):  # type: ignore[no-untyped-def]
    out = []
    for sc in ("DEGRADED", "STRESS"):
        for f, (c, r) in enumerate(zip(component_nets, ref_nets, strict=True)):
            common = {"scenario": sc, "fold": f, "synthetic": synthetic, "split": Split.OUT_OF_SAMPLE}
            out.append(replace(BASE, strategy="comp", net_pnl=c, trades=20, **common))
            out.append(replace(BASE, strategy="ref", net_pnl=r, **common))
            out.append(replace(BASE, strategy="flat", net_pnl=0.0, trades=0, **common))
    return out


def test_ablation_gate() -> None:
    win = ablate("comp", "ref", "ENGINE_A_CRYPTO", _fold_trials([1, 1], [0.5, 0.2]), ("flat",))
    assert win.decision is ComponentDecision.ENABLED and win.verdict is Verdict.ACCEPTED_FOR_NEXT_PHASE
    syn = ablate("comp", "ref", "ENGINE_A_CRYPTO", _fold_trials([1, 1], [0.5, 0.2], True), ("flat",))
    assert syn.decision is ComponentDecision.DISABLED and syn.verdict is Verdict.SOFTWARE_TEST_ONLY
    lose = ablate("comp", "ref", "ENGINE_A_CRYPTO", _fold_trials([1, -0.1], [0.5, 2.0]), ("flat",))
    assert lose.decision is ComponentDecision.DISABLED and lose.verdict is Verdict.REJECTED
    trials = [t for t in _fold_trials([1, 1], [0.5, 0.2]) if not (t.strategy == "ref" and t.fold == 1)]
    gap = ablate("comp", "ref", "ENGINE_A_CRYPTO", trials, ("flat",))
    assert gap.decision is ComponentDecision.DISABLED and any("misaligned" in r for r in gap.reasons)
    few = ablate("comp", "ref", "ENGINE_A_CRYPTO", _fold_trials([1], [0.5]), ("flat",))
    assert few.decision is ComponentDecision.DISABLED  # 20 trades < 30


def test_guarded_files_match_manifest() -> None:
    # Fails when a risk guard, acceptance rule or guarded test changes without a reviewed
    # manifest update (scripts/guard_manifest.sh) in the same pull request.
    assert guard_mismatches(ROOT) == []
    assert "src/dualquant/risk/risk_engine.py" in read_manifest(ROOT)


def test_guard_detects_tampering(tmp_path: Path) -> None:
    manifest = read_manifest(ROOT)
    (tmp_path / "config").mkdir()
    shutil.copy(ROOT / MANIFEST, tmp_path / MANIFEST)
    for rel in manifest:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, tmp_path / rel)
    require_guards_intact(tmp_path)
    target = tmp_path / "config/risk_limits.yaml"
    target.write_text(target.read_text() + "\n# loosened\n")
    (tmp_path / "src/dualquant/engines/order_gate.py").unlink()
    with pytest.raises(ConfigurationError, match="GUARDED_FILES_CHANGED"):
        require_guards_intact(tmp_path)
    assert guard_mismatches(tmp_path) == [
        "config/risk_limits.yaml: modified",
        "src/dualquant/engines/order_gate.py: missing",
    ]
    (tmp_path / MANIFEST).unlink()
    with pytest.raises(ConfigurationError, match="GUARD_MANIFEST_MISSING"):
        read_manifest(tmp_path)


def test_registry_hash_chain_detects_tampering(tmp_path: Path) -> None:
    from dualquant.common.events import EngineId
    from dualquant.engines.runner import run_engine
    from tests.engines_helpers import run_spec

    reg = TrialRegistry(tmp_path / "r.jsonl", load_hypotheses(ROOT / "research/hypotheses"))
    assert reg.head_digest() == "GENESIS"
    report = run_engine(run_spec(EngineId.ENGINE_A_CRYPTO, periods=200))
    for i in range(3):
        reg.record("H-TREND_EMA", "s", family="T", params={"i": i}, split=Split.IN_SAMPLE, report=report)
        assert reg.head_digest() != "GENESIS"
    reg.reserve("H-RANGE_BREAKOUT", "p", 1, "chained plan")
    assert reg.trials()[0].n_periods == 200 and len(reg.reservations()) == 1
    lines = reg.path.read_text().splitlines()
    tampered = tmp_path / "t.jsonl"
    tampered.write_text("\n".join([lines[0], lines[1].replace('"i": 1', '"i": 9'), lines[2]]) + "\n")
    with pytest.raises(StorageError, match="REGISTRY_TAMPERED"):
        TrialRegistry(tampered, reg.hypotheses).trials()
    tampered.write_text("\n".join([lines[0], lines[2]]) + "\n")  # inner deletion
    with pytest.raises(StorageError, match="REGISTRY_TAMPERED"):
        TrialRegistry(tampered, reg.hypotheses).trials()
    tampered.write_text(lines[0] + "\n{not json\n")
    with pytest.raises(StorageError, match="REGISTRY_CORRUPT"):
        TrialRegistry(tampered, reg.hypotheses).trials()
    tampered.write_text(lines[0])  # interrupted write
    with pytest.raises(StorageError, match="REGISTRY_TRUNCATED"):
        TrialRegistry(tampered, reg.hypotheses).record(
            "H-TREND_EMA", "s", family="T", params={}, split=Split.IN_SAMPLE, report=report
        )


def test_rerunning_identical_plan_and_trial_charges_nothing(tmp_path: Path) -> None:
    from dualquant.common.events import EngineId
    from dualquant.engines.runner import run_engine
    from tests.engines_helpers import run_spec

    hyps = load_hypotheses(ROOT / "research/hypotheses")
    hyps = {k: v.model_copy(update={"max_trials": 2}) for k, v in hyps.items()}
    reg = TrialRegistry(tmp_path / "r.jsonl", hyps)
    first = reg.reserve("H-TREND_EMA", "p1", 1, "one trial")
    assert reg.reserve("H-TREND_EMA", "p1", 1, "one trial (rerun)") == first
    assert reg.charged("H-TREND_EMA") == 1 and len(reg.reservations()) == 1
    with pytest.raises(StorageError, match="PLAN_DUPLICATE"):
        reg.reserve("H-RANGE_BREAKOUT", "p1", 1, "same digest, other hypothesis")
    report = run_engine(run_spec(EngineId.ENGINE_A_CRYPTO, periods=200))
    kw = {"family": "T", "split": Split.IN_SAMPLE, "report": report}
    planned = reg.record("H-TREND_EMA", "s", params={"i": 0}, plan_digest="p1", fold=0, **kw)  # type: ignore[arg-type]
    # the plan is now exhausted, but the identical trial is returned instead of refused or re-charged
    assert reg.record("H-TREND_EMA", "s", params={"i": 0}, plan_digest="p1", fold=0, **kw) == planned  # type: ignore[arg-type]
    unplanned = reg.record("H-TREND_EMA", "s", params={"x": 1}, **kw)  # type: ignore[arg-type]
    assert reg.charged("H-TREND_EMA") == 2  # budget now full
    assert reg.record("H-TREND_EMA", "s", params={"x": 1}, **kw) == unplanned  # type: ignore[arg-type]
    assert len(reg.trials()) == 2 and reg.charged("H-TREND_EMA") == 2
    with pytest.raises(StorageError, match="TRIAL_BUDGET_EXHAUSTED"):
        reg.record("H-TREND_EMA", "s", params={"x": 2}, **kw)  # type: ignore[arg-type]
