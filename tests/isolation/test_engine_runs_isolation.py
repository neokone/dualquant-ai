"""Isolation contract (spec §3.3): A alone, B alone, A+B in both orders, error injection."""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from dualquant.common.events import EngineId
from dualquant.engines.runner import run_engine
from tests.engines_helpers import run_spec

A, B = EngineId.ENGINE_A_CRYPTO, EngineId.ENGINE_B_GOLD


@pytest.fixture(scope="module")
def standalone() -> dict[EngineId, object]:
    return {A: run_engine(run_spec(A)), B: run_engine(run_spec(B))}


def test_joint_runs_match_standalone_in_any_order(standalone: dict[EngineId, object]) -> None:
    ab = [run_engine(run_spec(A)), run_engine(run_spec(B))]
    ba = [run_engine(run_spec(B)), run_engine(run_spec(A))]
    assert ab[0] == standalone[A] == ba[1]
    assert ab[1] == standalone[B] == ba[0]


def test_ids_are_separated(standalone: dict[EngineId, object]) -> None:
    a, b = standalone[A], standalone[B]
    assert a.run_id != b.run_id and a.instrument_id != b.instrument_id  # type: ignore[attr-defined]


def test_failure_in_one_engine_does_not_change_the_other(standalone: dict[EngineId, object]) -> None:
    broken = run_spec(A)
    bars = broken.bars.copy()
    bars.iloc[5, bars.columns.get_loc("close")] = np.nan
    with pytest.raises(Exception):  # noqa: B017 - any failure is acceptable, silence is not
        run_engine(replace(broken, bars=bars))
    assert run_engine(run_spec(B)) == standalone[B]
