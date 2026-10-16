from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from dualquant.common.errors import StorageError
from dualquant.research.registry import (
    Split,
    Trial,
    TrialRegistry,
    Verdict,
    evaluate_candidate,
    load_hypotheses,
)
from tests.conftest import ROOT

BASE = Trial(
    "t",
    "now",
    "H-TREND_EMA",
    "trend_ema",
    "TREND_MOMENTUM",
    {},
    Split.OUT_OF_SAMPLE,
    "DEGRADED",
    "ENGINE_A_CRYPTO",
    "r",
    False,
    1.0,
    40,
    0.05,
    (),
)


def trials(
    candidate_net: float,
    trades: int = 40,
    splits: tuple[Split, ...] = (Split.OUT_OF_SAMPLE,),
    synthetic: bool = False,
) -> list[Trial]:
    out = []
    for sc in ("DEGRADED", "STRESS"):
        out.append(replace(BASE, strategy="flat", scenario=sc, net_pnl=0.0, trades=0))
        out.append(replace(BASE, strategy="buy_and_hold", scenario=sc, net_pnl=0.5))
        for sp in splits:
            out.append(
                replace(
                    BASE, scenario=sc, split=sp, net_pnl=candidate_net, trades=trades, synthetic=synthetic
                )
            )
    return out


@pytest.mark.parametrize(
    ("kwargs", "verdict"),
    [
        ({"candidate_net": 1.0}, Verdict.ACCEPTED_FOR_NEXT_PHASE),
        ({"candidate_net": 0.4}, Verdict.REJECTED),
        ({"candidate_net": 1.0, "trades": 5}, Verdict.NOT_VALIDATED),
        ({"candidate_net": 9.0, "splits": (Split.IN_SAMPLE,)}, Verdict.NOT_VALIDATED),
        ({"candidate_net": 9.0, "synthetic": True}, Verdict.SOFTWARE_TEST_ONLY),
    ],
)
def test_acceptance_gate(kwargs: dict[str, object], verdict: Verdict) -> None:
    ev = evaluate_candidate("trend_ema", "ENGINE_A_CRYPTO", trials(**kwargs), ("flat", "buy_and_hold"))  # type: ignore[arg-type]
    assert ev.verdict is verdict, ev.reasons


def test_in_sample_success_never_accepts() -> None:
    ev = evaluate_candidate("trend_ema", "ENGINE_A_CRYPTO", trials(1e9, splits=(Split.IN_SAMPLE,)), ("flat",))
    assert ev.verdict is not Verdict.ACCEPTED_FOR_NEXT_PHASE


def test_registry_budget_and_unknown_hypothesis(tmp_path: Path) -> None:
    from dualquant.common.events import EngineId
    from dualquant.engines.runner import run_engine
    from tests.engines_helpers import run_spec

    hyps = load_hypotheses(ROOT / "research/hypotheses")
    hyps = {k: v.model_copy(update={"max_trials": 1}) for k, v in hyps.items()}
    reg = TrialRegistry(tmp_path / "r.jsonl", hyps)
    report = run_engine(run_spec(EngineId.ENGINE_A_CRYPTO, periods=200))
    reg.record(
        "H-TREND_EMA",
        "trend_ema",
        family="TREND_MOMENTUM",
        params={"fast": 10},
        split=Split.IN_SAMPLE,
        report=report,
    )
    assert len(reg.trials()) == 1 and reg.trials()[0].synthetic
    with pytest.raises(StorageError, match="TRIAL_BUDGET_EXHAUSTED"):
        reg.record(
            "H-TREND_EMA",
            "trend_ema",
            family="TREND_MOMENTUM",
            params={"fast": 11},
            split=Split.IN_SAMPLE,
            report=report,
        )
    with pytest.raises(StorageError, match="UNKNOWN_HYPOTHESIS"):
        reg.record("H-NOPE", "x", family="X", params={}, split=Split.IN_SAMPLE, report=report)
