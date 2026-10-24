"""Research workflow (spec §18): structured transitions, budgets, linked attempts, crash resume."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

from dualquant.common.errors import StorageError
from dualquant.common.events import EngineId
from dualquant.engines.runner import run_engine
from dualquant.research.registry import Hypothesis, TrialRegistry
from dualquant.research.workflow import (
    Artifact,
    Outcome,
    ResearchState,
    Stage,
    Status,
    StepResult,
    WorkflowController,
)
from tests.engines_helpers import run_spec


def hypothesis(max_trials: int = 10) -> Hypothesis:
    return Hypothesis(
        hypothesis_id="H-WORKFLOW_TEST",
        mechanism="software test of the research workflow",
        engines=("ENGINE_A_CRYPTO",),
        instruments=("SYN",),
        expected_regime="any",
        failure_regime="any",
        required_features=(),
        historical_availability="synthetic",
        baselines=("flat",),
        null_model="flat",
        parameter_ranges={},
        primary_metric="net",
        rejection_criteria=("net <= 0",),
        max_trials=max_trials,
        assumed_costs="BASE",
    )


class Roles:
    """Roles that write a real artifact; ``plan`` sets each stage's outcome per attempt."""

    def __init__(self, root: Path, plan: dict[Stage, list[Outcome]] | None = None) -> None:
        self.root, self.plan, self.calls = root, plan or {}, Counter[Stage]()
        self.crash_at: Stage | None = None

    def role(self, stage: Stage) -> Any:
        def run(st: ResearchState) -> StepResult:
            n = self.calls[stage]
            self.calls[stage] += 1
            if stage is self.crash_at:
                self.crash_at = None
                raise KeyboardInterrupt  # the process dies in the middle of the step
            outcomes = self.plan.get(stage, [Outcome.PASS])
            outcome = outcomes[min(n, len(outcomes) - 1)]
            path = self.root / f"{st.attempt_id}-{stage.value}.json"
            path.write_text(json.dumps({"stage": stage.value, "outcome": outcome.value}))
            return StepResult(outcome, {"n": n}, (Artifact.of(self.root, path),), f"{stage} said {outcome}")

        return run

    def all(self) -> dict[Stage, Any]:
        return {s: self.role(s) for s in Stage}


def controller(tmp_path: Path, roles: dict[Stage, Any], **kw: Any) -> WorkflowController:
    hyp = kw.pop("hyp", hypothesis())
    reg = TrialRegistry(tmp_path / "registry.jsonl", {hyp.hypothesis_id: hyp})
    args: dict[str, Any] = {
        "experiment_id": "exp1",
        "hypothesis_id": hyp.hypothesis_id,
        "code_revision": "abc123",
        "config_revision": "cfg1",
        "dataset_ids": ("syn-1",),
        "trials_per_attempt": 2,
    } | kw
    return WorkflowController(tmp_path / "wf.jsonl", tmp_path, reg, roles, **args)


def events(tmp_path: Path) -> list[str]:
    return [json.loads(line)["event"] for line in (tmp_path / "wf.jsonl").read_text().splitlines()]


def test_every_stage_passes_and_a_finished_workflow_never_runs_again(tmp_path: Path) -> None:
    roles = Roles(tmp_path)
    wf = controller(tmp_path, roles.all())
    st = wf.run()
    assert st.status is Status.ACCEPTED_FOR_NEXT_PHASE
    assert st.validation_status == "PASS" and st.risk_status == "PASS"
    assert set(roles.calls) == set(Stage) and all(v == 1 for v in roles.calls.values())
    assert wf.registry.charged("H-WORKFLOW_TEST") == 2  # reserved before execution
    again = controller(tmp_path, roles.all()).run()
    assert again.status is Status.ACCEPTED_FOR_NEXT_PHASE and all(v == 1 for v in roles.calls.values())


def test_failed_validation_ends_with_its_reason_and_no_new_candidate(tmp_path: Path) -> None:
    roles = Roles(tmp_path, {Stage.VALIDATION: [Outcome.FAIL]})
    st = controller(tmp_path, roles.all()).run()
    assert st.status is Status.REJECTED and "VALIDATION FAIL" in (st.termination_reason or "")
    assert roles.calls[Stage.CANDIDATE] == 1 and roles.calls[Stage.RISK] == 0
    assert roles.calls[Stage.REPORT] == 1  # the rejection has its report


def test_retries_are_bounded_linked_and_charge_new_trials(tmp_path: Path) -> None:
    roles = Roles(tmp_path, {Stage.JUDGEMENT: [Outcome.FAIL, Outcome.FAIL, Outcome.PASS]})
    st = controller(tmp_path, roles.all(), max_iterations=2).run()
    assert st.status is Status.REJECTED and st.iteration == 2
    assert len(st.attempts) == 2 and st.parent_attempt_id == st.attempts[0]
    assert roles.calls[Stage.DATA_CHECK] == 1 and roles.calls[Stage.CANDIDATE] == 2
    assert roles.calls[Stage.REPORT] == 2  # one report per attempt
    assert st.result(Stage.JUDGEMENT, st.attempts[0]) is not None  # the first attempt is kept
    assert controller(tmp_path, roles.all(), max_iterations=2).registry.charged("H-WORKFLOW_TEST") == 4


def test_trial_and_time_budgets_stop_the_workflow(tmp_path: Path) -> None:
    roles = Roles(tmp_path)
    st = controller(tmp_path, roles.all(), hyp=hypothesis(max_trials=1)).run()
    assert st.status is Status.BUDGET_EXHAUSTED and "TRIAL_BUDGET_EXHAUSTED" in (st.termination_reason or "")
    assert roles.calls[Stage.EXECUTION] == 0 and roles.calls[Stage.REPORT] == 1

    other = tmp_path / "t"
    other.mkdir()
    ticks = iter(range(0, 1000, 10))
    roles2 = Roles(other)
    st2 = controller(other, roles2.all(), budget_s=15.0, clock=lambda: float(next(ticks))).run()
    assert st2.status is Status.BUDGET_EXHAUSTED and "COMPUTE_BUDGET_SPENT" in (st2.termination_reason or "")
    assert roles2.calls[Stage.REPORT] == 1


def test_a_crash_resumes_without_rerunning_finished_steps(tmp_path: Path) -> None:
    roles = Roles(tmp_path)
    roles.crash_at = Stage.RISK
    with pytest.raises(KeyboardInterrupt):
        controller(tmp_path, roles.all()).run()
    st = controller(tmp_path, roles.all()).run()
    assert st.status is Status.ACCEPTED_FOR_NEXT_PHASE and st.interruptions == 1
    assert roles.calls[Stage.EXECUTION] == 1 and roles.calls[Stage.RISK] == 2
    assert "STEP_INTERRUPTED" in events(tmp_path)
    assert controller(tmp_path, roles.all()).registry.charged("H-WORKFLOW_TEST") == 2


def test_changed_artifacts_and_a_tampered_journal_are_refused(tmp_path: Path) -> None:
    roles = Roles(tmp_path)
    roles.crash_at = Stage.JUDGEMENT
    with pytest.raises(KeyboardInterrupt):
        controller(tmp_path, roles.all()).run()
    produced = sorted(tmp_path.glob("*-EXECUTION.json"))[0]
    produced.write_text('{"edited": true}')
    st = controller(tmp_path, roles.all()).run()
    assert st.status is Status.ERROR and "ARTIFACT_CHANGED" in (st.termination_reason or "")

    lines = (tmp_path / "wf.jsonl").read_text().splitlines()
    (tmp_path / "wf.jsonl").write_text("\n".join([lines[0], *lines[2:]]) + "\n")
    with pytest.raises(StorageError, match="REGISTRY_TAMPERED"):
        controller(tmp_path, roles.all()).run()


def test_role_contract_and_exceptions_become_errors(tmp_path: Path) -> None:
    roles = Roles(tmp_path).all()
    roles[Stage.VALIDATION] = lambda st: True  # a bare boolean is not a validation
    st = controller(tmp_path, roles).run()
    assert st.status is Status.ERROR and "ROLE_CONTRACT" in (st.termination_reason or "")

    other = tmp_path / "x"
    other.mkdir()
    roles2 = Roles(other).all()
    roles2[Stage.EXECUTION] = lambda st: StepResult(Outcome.PASS, {"sharpe": 9.9})  # no artifact
    assert "without an artifact" in (controller(other, roles2).run().termination_reason or "")

    third = tmp_path / "y"
    third.mkdir()
    roles3 = Roles(third).all()
    roles3[Stage.ROBUSTNESS] = lambda st: 1 / 0
    st3 = controller(third, roles3).run()
    assert st3.status is Status.ERROR and "ZeroDivisionError" in (st3.termination_reason or "")
    with pytest.raises(ValueError, match="roles missing"):
        controller(third, {Stage.DATA_CHECK: roles3[Stage.DATA_CHECK]})
    with pytest.raises(StorageError, match="WORKFLOW_MISMATCH"):
        controller(third, roles3, config_revision="cfg2").run()


def test_execution_role_runs_the_real_engine_and_points_to_its_artifact(tmp_path: Path) -> None:
    roles = Roles(tmp_path).all()

    def execute(st: ResearchState) -> StepResult:
        report = run_engine(run_spec(EngineId.ENGINE_A_CRYPTO, periods=300))
        path = tmp_path / f"{st.attempt_id}-run.json"
        path.write_text(report.to_json())
        summary = {"run_id": report.run_id, "fills": report.fills, "net_pnl": report.net_pnl}
        return StepResult(Outcome.PASS, summary, (Artifact.of(tmp_path, path),))

    roles[Stage.EXECUTION] = execute
    st = controller(tmp_path, roles).run()
    res = st.result(Stage.EXECUTION)
    assert st.status is Status.ACCEPTED_FOR_NEXT_PHASE and res is not None
    stored = json.loads((tmp_path / res.artifacts[0].path).read_text())
    assert (stored["run_id"], stored["fills"], stored["net_pnl"]) == (
        res.summary["run_id"],
        res.summary["fills"],
        res.summary["net_pnl"],
    )
