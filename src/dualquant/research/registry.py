"""Hypothesis registry, append-only trial registry and the candidate acceptance gate (spec §12.1, §11.3).

Rules enforced by ``evaluate_candidate``:
- an in-sample result alone can never accept a candidate (Phase 5 gate);
- synthetic data can only produce ``SOFTWARE_TEST_ONLY``;
- the candidate must beat the best baseline *out of sample* under every required cost scenario,
  with enough trades, otherwise it is rejected or left not validated, with reasons.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from dualquant.common.errors import ConfigurationError, StorageError
from dualquant.engines.runner import EngineRunReport
from dualquant.statistics.metrics import MIN_TRADES_FOR_STATS

REQUIRED_OOS_SCENARIOS = ("DEGRADED", "STRESS")


class Split(StrEnum):
    IN_SAMPLE = "IN_SAMPLE"
    OUT_OF_SAMPLE = "OUT_OF_SAMPLE"


class Verdict(StrEnum):
    SOFTWARE_TEST_ONLY = "SOFTWARE_TEST_ONLY"
    NOT_VALIDATED = "NOT_VALIDATED"
    REJECTED = "REJECTED"
    ACCEPTED_FOR_NEXT_PHASE = "ACCEPTED_FOR_NEXT_PHASE"


class Hypothesis(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    hypothesis_id: str = Field(pattern=r"^H-[A-Z0-9_]{2,40}$")
    mechanism: str = Field(min_length=10)
    engines: tuple[str, ...] = Field(min_length=1)
    instruments: tuple[str, ...] = Field(min_length=1)
    expected_regime: str = Field(min_length=3)
    failure_regime: str = Field(min_length=3)
    required_features: tuple[str, ...]
    historical_availability: str = Field(min_length=3)
    baselines: tuple[str, ...] = Field(min_length=1)
    null_model: str = Field(min_length=3)
    parameter_ranges: dict[str, tuple[float, float]]
    primary_metric: str = Field(min_length=3)
    rejection_criteria: tuple[str, ...] = Field(min_length=1)
    max_trials: Annotated[int, Field(ge=1, le=10_000)]
    assumed_costs: str = Field(min_length=3)
    status: str = "OPEN"
    result: str = ""


def load_hypotheses(directory: Path) -> dict[str, Hypothesis]:
    out: dict[str, Hypothesis] = {}
    for path in sorted(directory.glob("*.yaml")):
        try:
            hyp = Hypothesis.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
        except (yaml.YAMLError, ValidationError) as exc:
            raise ConfigurationError("HYPOTHESIS_INVALID", f"{path}: {exc}") from exc
        if hyp.hypothesis_id in out:
            raise ConfigurationError("HYPOTHESIS_DUPLICATE", hyp.hypothesis_id)
        out[hyp.hypothesis_id] = hyp
    return out


@dataclass(frozen=True, slots=True)
class Trial:
    trial_id: str
    recorded_at: str
    hypothesis_id: str
    strategy: str
    family: str
    params: dict[str, Any]
    split: Split
    scenario: str
    engine_id: str
    run_id: str
    synthetic: bool
    net_pnl: float
    trades: int
    max_drawdown: float | None
    flags: tuple[str, ...]


class TrialRegistry:
    """Append-only JSON Lines registry. Existing lines are never rewritten."""

    def __init__(self, path: Path, hypotheses: dict[str, Hypothesis]) -> None:
        self.path = path
        self.hypotheses = hypotheses
        path.parent.mkdir(parents=True, exist_ok=True)

    def trials(self) -> list[Trial]:
        if not self.path.exists():
            return []
        rows = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            raw = json.loads(line)
            raw["split"] = Split(raw["split"])
            raw["flags"] = tuple(raw["flags"])
            rows.append(Trial(**raw))
        return rows

    def record(
        self,
        hypothesis_id: str,
        strategy: str,
        *,
        family: str,
        params: dict[str, Any],
        split: Split,
        report: EngineRunReport,
    ) -> Trial:
        hyp = self.hypotheses.get(hypothesis_id)
        if hyp is None:
            raise StorageError("UNKNOWN_HYPOTHESIS", f"trial for unregistered hypothesis {hypothesis_id}")
        used = sum(1 for t in self.trials() if t.hypothesis_id == hypothesis_id)
        if used >= hyp.max_trials:
            raise StorageError(
                "TRIAL_BUDGET_EXHAUSTED", f"{hypothesis_id}: {used}/{hyp.max_trials} trials used"
            )
        body = {"h": hypothesis_id, "s": strategy, "p": params, "split": split, "run": report.run_id}
        trial = Trial(
            trial_id=hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()[:20],
            recorded_at=datetime.now(UTC).isoformat(timespec="seconds"),
            hypothesis_id=hypothesis_id,
            strategy=strategy,
            family=family,
            params=params,
            split=split,
            scenario=report.scenario,
            engine_id=report.engine_id,
            run_id=report.run_id,
            synthetic=report.synthetic,
            net_pnl=float(report.net_pnl),
            trades=report.metrics.trades if report.metrics else 0,
            max_drawdown=report.metrics.max_drawdown if report.metrics else None,
            flags=report.validation_flags,
        )
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(asdict(trial), sort_keys=True, default=str) + "\n")
        return trial


@dataclass(frozen=True, slots=True)
class Evaluation:
    strategy: str
    engine_id: str
    verdict: Verdict
    reasons: tuple[str, ...]


def evaluate_candidate(
    candidate: str, engine_id: str, trials: list[Trial], baselines: tuple[str, ...]
) -> Evaluation:
    mine = [t for t in trials if t.strategy == candidate and t.engine_id == engine_id]
    reasons: list[str] = []
    if not mine:
        return Evaluation(candidate, engine_id, Verdict.NOT_VALIDATED, ("no trial recorded",))
    if any(t.synthetic for t in mine):
        return Evaluation(
            candidate, engine_id, Verdict.SOFTWARE_TEST_ONLY, ("synthetic data: no market claim possible",)
        )
    oos = [t for t in mine if t.split is Split.OUT_OF_SAMPLE]
    if not oos:
        return Evaluation(candidate, engine_id, Verdict.NOT_VALIDATED, ("in-sample only: cannot accept",))
    verdict = Verdict.ACCEPTED_FOR_NEXT_PHASE
    for scenario in REQUIRED_OOS_SCENARIOS:
        cand = [t for t in oos if t.scenario == scenario]
        base = [
            t
            for t in trials
            if t.strategy in baselines
            and t.engine_id == engine_id
            and t.split is Split.OUT_OF_SAMPLE
            and t.scenario == scenario
        ]
        if not cand or not base:
            reasons.append(f"{scenario}: missing candidate or baseline OOS trial")
            verdict = Verdict.NOT_VALIDATED if verdict is not Verdict.REJECTED else verdict
            continue
        best_base = max(t.net_pnl for t in base)
        c = cand[-1]
        if c.trades < MIN_TRADES_FOR_STATS:
            reasons.append(f"{scenario}: {c.trades} trades < {MIN_TRADES_FOR_STATS}")
            verdict = Verdict.NOT_VALIDATED if verdict is not Verdict.REJECTED else verdict
        if c.net_pnl <= best_base:
            reasons.append(f"{scenario}: OOS net {c.net_pnl:.6f} <= best baseline {best_base:.6f}")
            verdict = Verdict.REJECTED
    return Evaluation(candidate, engine_id, verdict, tuple(reasons) or ("beats baselines OOS under stress",))
