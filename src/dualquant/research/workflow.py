"""Bounded, persistent and auditable research workflow (spec §18, deliverable 15).

One experiment follows the explicit cycle of §18.2::

    pre-registered hypothesis -> DATA_CHECK -> CANDIDATE -> EXECUTION -> VALIDATION -> RISK
    -> ROBUSTNESS -> JUDGEMENT -> decision -> REPORT

Each stage is a *role* (a plain function) that returns a structured :class:`StepResult`: an outcome
(``PASS``, ``FAIL``, ``INCOMPLETE``, ``ERROR``), JSON metrics and the artifacts it wrote, each with
its SHA-256. Transitions depend only on those objects, never on free text. The controller:

- reserves the attempt's trials in the :class:`TrialRegistry` before ``EXECUTION`` (the hypothesis
  budget is charged even if the run is later interrupted);
- stops when the judgement passes, when a stage fails, when the iteration, trial or time budget is
  spent, or on an error. A failed validation ends the workflow with its reason; a new candidate is
  generated only if ``max_iterations`` allows it, under a new attempt id linked to the previous one;
- journals every step in a hash-chained, fsynced JSONL file. After a crash, ``run`` replays the
  journal: finished steps are not run again (their artifacts are re-hashed and must not have
  changed), the interrupted step is run again and the interruption itself is journaled.

A role that raises, or returns anything but a :class:`StepResult`, ends the workflow in ``ERROR``
with the exception type; nothing is swallowed and no result is invented by the controller.
"""

from __future__ import annotations

import hashlib
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

from dualquant.common.errors import StorageError
from dualquant.research.registry import TrialRegistry, _append_chained, _read_chained


class Stage(StrEnum):
    DATA_CHECK = "DATA_CHECK"
    CANDIDATE = "CANDIDATE"
    EXECUTION = "EXECUTION"
    VALIDATION = "VALIDATION"
    RISK = "RISK"
    ROBUSTNESS = "ROBUSTNESS"
    JUDGEMENT = "JUDGEMENT"
    REPORT = "REPORT"


CYCLE = (
    Stage.CANDIDATE,
    Stage.EXECUTION,
    Stage.VALIDATION,
    Stage.RISK,
    Stage.ROBUSTNESS,
    Stage.JUDGEMENT,
)


class Outcome(StrEnum):
    PASS = "PASS"  # noqa: S105 (an outcome, not a password)
    FAIL = "FAIL"
    INCOMPLETE = "INCOMPLETE"
    ERROR = "ERROR"


class Status(StrEnum):
    RUNNING = "RUNNING"
    ACCEPTED_FOR_NEXT_PHASE = "ACCEPTED_FOR_NEXT_PHASE"  # never LIVE: promotion has its own gates
    REJECTED = "REJECTED"
    INCOMPLETE = "INCOMPLETE"
    BUDGET_EXHAUSTED = "BUDGET_EXHAUSTED"
    ERROR = "ERROR"


@dataclass(frozen=True, slots=True)
class Artifact:
    path: str  # relative to the workflow root
    sha256: str

    @staticmethod
    def of(root: Path, path: Path) -> Artifact:
        return Artifact(str(path.resolve().relative_to(root.resolve())), _sha256(path))

    def verify(self, root: Path) -> None:
        p = root / self.path
        if not p.is_file() or _sha256(p) != self.sha256:
            raise StorageError("ARTIFACT_CHANGED", f"{self.path} is missing or no longer matches its digest")


@dataclass(frozen=True, slots=True)
class StepResult:
    outcome: Outcome
    summary: dict[str, Any] = field(default_factory=dict)  # JSON metrics, computed by the role
    artifacts: tuple[Artifact, ...] = ()
    reason: str = ""


@dataclass
class ResearchState:
    experiment_id: str
    hypothesis_id: str
    code_revision: str
    config_revision: str
    dataset_ids: tuple[str, ...]
    max_iterations: int
    trials_per_attempt: int
    budget_s: float
    spent_s: float = 0.0
    iteration: int = 0
    attempt_id: str | None = None
    parent_attempt_id: str | None = None
    results: dict[str, dict[str, StepResult]] = field(default_factory=dict)  # attempt -> stage -> result
    attempts: list[str] = field(default_factory=list)
    status: Status = Status.RUNNING
    termination_reason: str | None = None
    interruptions: int = 0

    def result(self, stage: Stage, attempt: str | None = None) -> StepResult | None:
        """A stage's result in ``attempt`` (default: the current one; DATA_CHECK runs in the first)."""
        if attempt is None:
            attempt = self.attempts[0] if stage is Stage.DATA_CHECK and self.attempts else self.attempt_id
        return self.results.get(attempt or "", {}).get(stage.value)

    @property
    def validation_status(self) -> str:
        r = self.result(Stage.VALIDATION)
        return "NOT_RUN" if r is None else r.outcome.value

    @property
    def risk_status(self) -> str:
        r = self.result(Stage.RISK)
        return "NOT_RUN" if r is None else r.outcome.value


Role = Callable[[ResearchState], StepResult]


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _result_doc(r: StepResult) -> dict[str, Any]:
    return {
        "outcome": r.outcome.value,
        "summary": r.summary,
        "artifacts": [{"path": a.path, "sha256": a.sha256} for a in r.artifacts],
        "reason": r.reason,
    }


def _result_from(doc: dict[str, Any]) -> StepResult:
    return StepResult(
        Outcome(doc["outcome"]),
        doc["summary"],
        tuple(Artifact(a["path"], a["sha256"]) for a in doc["artifacts"]),
        doc["reason"],
    )


# what a non-PASS outcome at each stage means for the workflow
ON_FAIL = {
    Stage.DATA_CHECK: Status.INCOMPLETE,
    Stage.CANDIDATE: Status.INCOMPLETE,
    Stage.EXECUTION: Status.INCOMPLETE,
    Stage.VALIDATION: Status.REJECTED,
    Stage.RISK: Status.REJECTED,
    Stage.ROBUSTNESS: Status.REJECTED,
    Stage.JUDGEMENT: Status.REJECTED,
}
BUDGET_REASONS = frozenset({"COMPUTE_BUDGET_SPENT", "TRIAL_BUDGET_EXHAUSTED"})
NEEDS_ARTIFACT = frozenset({Stage.EXECUTION, Stage.VALIDATION, Stage.ROBUSTNESS, Stage.REPORT})


class WorkflowController:
    def __init__(
        self,
        journal: Path,
        root: Path,
        registry: TrialRegistry,
        roles: dict[Stage, Role],
        *,
        experiment_id: str,
        hypothesis_id: str,
        code_revision: str,
        config_revision: str,
        dataset_ids: tuple[str, ...],
        trials_per_attempt: int,
        max_iterations: int = 1,
        budget_s: float = 3600.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        missing = {Stage.DATA_CHECK, *CYCLE, Stage.REPORT} - set(roles)
        if missing:
            raise ValueError(f"roles missing for {sorted(missing)}")
        if hypothesis_id not in registry.hypotheses:
            raise StorageError("UNKNOWN_HYPOTHESIS", f"{hypothesis_id} is not pre-registered")
        if max_iterations < 1 or trials_per_attempt < 1 or budget_s <= 0:
            raise ValueError("max_iterations, trials_per_attempt and budget_s must be positive")
        self.journal, self.root, self.registry, self.roles, self._clock = (
            journal,
            root,
            registry,
            roles,
            clock,
        )
        self.identity: dict[str, Any] = {
            "experiment_id": experiment_id,
            "hypothesis_id": hypothesis_id,
            "code_revision": code_revision,
            "config_revision": config_revision,
            "dataset_ids": list(dataset_ids),
            "max_iterations": max_iterations,
            "trials_per_attempt": trials_per_attempt,
            "budget_s": budget_s,
        }
        journal.parent.mkdir(parents=True, exist_ok=True)

    # journal ------------------------------------------------------------------------------------

    def _log(self, event: str, **fields: Any) -> None:
        _append_chained(self.journal, {"event": event, "at": time.time(), **fields})

    def replay(self) -> tuple[ResearchState, tuple[str, Stage] | None]:
        """State rebuilt from the journal, and the step that started but never finished (if any)."""
        rows = _read_chained(self.journal)
        st = ResearchState(
            self.identity["experiment_id"],
            self.identity["hypothesis_id"],
            self.identity["code_revision"],
            self.identity["config_revision"],
            tuple(self.identity["dataset_ids"]),
            self.identity["max_iterations"],
            self.identity["trials_per_attempt"],
            self.identity["budget_s"],
        )
        if not rows:
            return st, None
        started = {k: rows[0][k] for k in self.identity}
        if rows[0]["event"] != "WORKFLOW_STARTED" or started != self.identity:
            raise StorageError("WORKFLOW_MISMATCH", "the journal belongs to another experiment definition")
        open_step: tuple[str, Stage] | None = None
        for r in rows[1:]:
            ev = r["event"]
            if ev == "ATTEMPT_STARTED":
                st.attempt_id, st.parent_attempt_id, st.iteration = (
                    r["attempt_id"],
                    r["parent"],
                    r["iteration"],
                )
                st.attempts.append(r["attempt_id"])
                st.results[r["attempt_id"]] = {}
            elif ev == "STEP_STARTED":
                open_step = (r["attempt_id"], Stage(r["stage"]))
            elif ev == "STEP_INTERRUPTED":
                st.interruptions += 1
                open_step = None
            elif ev == "STEP_FINISHED":
                st.results[r["attempt_id"]][r["stage"]] = _result_from(r["result"])
                st.spent_s += float(r["elapsed_s"])
                open_step = None
            elif ev == "WORKFLOW_ENDED":
                st.status, st.termination_reason = Status(r["status"]), r["reason"]
        return st, open_step

    # running ------------------------------------------------------------------------------------

    def run(self) -> ResearchState:
        st, open_step = self.replay()
        if st.status is not Status.RUNNING:
            return st  # finished workflows are never run again
        if not self.journal.exists() or not self.journal.stat().st_size:
            self._log("WORKFLOW_STARTED", **self.identity)
        if open_step is not None:
            self._log("STEP_INTERRUPTED", attempt_id=open_step[0], stage=open_step[1].value)
            st.interruptions += 1
        for results in st.results.values():  # what we resume from must be what was written
            for res in results.values():
                for a in res.artifacts:
                    try:
                        a.verify(self.root)
                    except StorageError as exc:
                        return self._end(st, Status.ERROR, f"{exc.code}: {a.path}")
        if not st.attempts:
            self._new_attempt(st, parent=None)
        while True:
            final = self._attempt(st)
            if final is not None:
                return final
            self._new_attempt(st, parent=st.attempt_id)

    def _new_attempt(self, st: ResearchState, parent: str | None) -> None:
        aid = f"{st.experiment_id}-a{st.iteration + 1}-{secrets.token_hex(3)}"
        self._log("ATTEMPT_STARTED", attempt_id=aid, parent=parent, iteration=st.iteration + 1)
        st.attempt_id, st.parent_attempt_id, st.iteration = aid, parent, st.iteration + 1
        st.attempts.append(aid)
        st.results[aid] = {}

    def _attempt(self, st: ResearchState) -> ResearchState | None:
        """Run the current attempt. Returns the final state, or None to start another attempt."""
        aid = _current(st)
        stages = ([Stage.DATA_CHECK] if aid == st.attempts[0] else []) + list(CYCLE)
        for stage in stages:
            res = st.results[aid].get(stage.value) or self._step(st, stage)
            if res.outcome is Outcome.PASS:
                continue
            if res.outcome is Outcome.ERROR:
                return self._end(st, Status.ERROR, f"{stage}: {res.reason}")
            reason = f"{stage} {res.outcome}: {res.reason}"
            if res.outcome is Outcome.INCOMPLETE:
                status = Status.BUDGET_EXHAUSTED if res.reason in BUDGET_REASONS else Status.INCOMPLETE
                return self._finish(st, status, reason)
            if ON_FAIL[stage] is Status.REJECTED and st.iteration < st.max_iterations:
                rep = self._report(st)  # this attempt is closed with its own report
                if rep.outcome is not Outcome.PASS:
                    return self._end(st, Status.ERROR, f"REPORT {rep.outcome}: {rep.reason}")
                return None
            return self._finish(st, ON_FAIL[stage], reason)
        return self._finish(st, Status.ACCEPTED_FOR_NEXT_PHASE, "every stage passed")

    def _step(self, st: ResearchState, stage: Stage, *, budgeted: bool = True) -> StepResult:
        aid = _current(st)
        if budgeted and st.spent_s >= st.budget_s:
            return StepResult(Outcome.INCOMPLETE, reason="COMPUTE_BUDGET_SPENT")
        if stage is Stage.EXECUTION:
            try:  # charge the hypothesis budget before anything runs
                self.registry.reserve(
                    st.hypothesis_id,
                    f"{st.experiment_id}:{aid}",
                    st.trials_per_attempt,
                    f"workflow {st.experiment_id} attempt {st.iteration}",
                )
            except StorageError as exc:
                if exc.code != "TRIAL_BUDGET_EXHAUSTED":
                    raise
                return StepResult(Outcome.INCOMPLETE, reason=exc.code)
        self._log("STEP_STARTED", attempt_id=aid, stage=stage.value)
        t0 = self._clock()
        try:
            res = self.roles[stage](st)
            if not isinstance(res, StepResult) or not isinstance(res.outcome, Outcome):
                res = StepResult(
                    Outcome.ERROR, reason=f"ROLE_CONTRACT: {stage} returned {type(res).__name__}"
                )
            elif res.outcome is Outcome.PASS and stage in NEEDS_ARTIFACT and not res.artifacts:
                res = StepResult(Outcome.ERROR, reason=f"ROLE_CONTRACT: {stage} passed without an artifact")
            else:
                for a in res.artifacts:
                    a.verify(self.root)
        except Exception as exc:  # recorded as the workflow's error, with its type
            res = StepResult(Outcome.ERROR, reason=f"{type(exc).__name__}: {exc}"[:300])
        elapsed = self._clock() - t0
        self._log(
            "STEP_FINISHED",
            attempt_id=aid,
            stage=stage.value,
            result=_result_doc(res),
            elapsed_s=elapsed,
        )
        st.results[aid][stage.value] = res
        st.spent_s += elapsed
        return res

    def _report(self, st: ResearchState) -> StepResult:
        done = st.results[_current(st)].get(Stage.REPORT.value)
        return done or self._step(st, Stage.REPORT, budgeted=False)  # written even when time is up

    def _finish(self, st: ResearchState, status: Status, reason: str) -> ResearchState:
        rep = self._report(st)
        if rep.outcome is not Outcome.PASS:
            return self._end(st, Status.ERROR, f"REPORT {rep.outcome}: {rep.reason}")
        return self._end(st, status, reason)

    def _end(self, st: ResearchState, status: Status, reason: str) -> ResearchState:
        self._log("WORKFLOW_ENDED", status=status.value, reason=reason)
        st.status, st.termination_reason = status, reason
        return st


def _current(st: ResearchState) -> str:
    if st.attempt_id is None:
        raise StorageError("WORKFLOW_STATE", "no attempt is open")
    return st.attempt_id
