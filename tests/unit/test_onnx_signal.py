from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import onnx
import pytest
from onnx import TensorProto, helper

from dualquant.common.errors import ModelError
from dualquant.strategies.onnx_signal import OnnxSignal, file_digest
from dualquant.strategies.signals import BarView

W = 8


def _model(path: Path, *, nan: bool = False) -> Path:
    """score = mean of the last W log returns (a momentum score), or NaN."""
    x = helper.make_tensor_value_info("x", TensorProto.FLOAT, [1, W])
    y = helper.make_tensor_value_info("score", TensorProto.FLOAT, [1, 1])
    weights = helper.make_tensor("w", TensorProto.FLOAT, [W, 1], [1.0 / W] * W)
    nodes = [helper.make_node("MatMul", ["x", "w"], ["m"])]
    inits = [weights]
    if nan:
        inits.append(helper.make_tensor("n", TensorProto.FLOAT, [1, 1], [math.nan]))
        nodes.append(helper.make_node("Add", ["m", "n"], ["score"]))
    else:
        nodes.append(helper.make_node("Identity", ["m"], ["score"]))
    graph = helper.make_graph(nodes, "momentum", [x], [y], inits)
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 17)])
    model.ir_version = 9
    onnx.checker.check_model(model)
    onnx.save(model, path)
    return path


def _bars(n: int, seed: int = 3) -> list[BarView]:
    rng = np.random.default_rng(seed)
    closes = 100 * np.exp(np.cumsum(rng.normal(0, 0.01, n)))
    return [BarView(c, c, c, c, i) for i, c in enumerate(closes)]


def test_pinned_digest_is_required(tmp_path: Path) -> None:
    path = _model(tmp_path / "m.onnx")
    with pytest.raises(ModelError, match="MODEL_DIGEST_MISMATCH"):
        OnnxSignal(path, "0" * 64)


def test_scores_match_a_reference_and_are_deterministic(tmp_path: Path) -> None:
    path = _model(tmp_path / "m.onnx")
    a = OnnxSignal(path, file_digest(path), allow_short=True)
    b = OnnxSignal(path, file_digest(path), allow_short=True)
    bars = _bars(200)
    out_a = [a.update(bar) for bar in bars]
    out_b = [b.update(bar) for bar in bars]
    closes = np.array([bar.close for bar in bars])
    rets = np.diff(np.log(closes))
    expected = [None] * W + [int(np.sign(rets[i - W : i].mean())) for i in range(W, len(rets) + 1)]
    assert out_a == out_b == expected
    assert a.window == W and a.halt_reason is None and a.params()["window"] == W


def test_latency_budget_halts_without_changing_decisions(tmp_path: Path) -> None:
    path = _model(tmp_path / "m.onnx")
    normal = OnnxSignal(path, file_digest(path))
    strict = OnnxSignal(path, file_digest(path), budget_ns=1, max_budget_misses=3)
    bars = _bars(40)
    assert [normal.update(b) for b in bars] == [strict.update(b) for b in bars]
    assert normal.halt_reason is None
    assert strict.halt_reason is not None and strict.halt_reason.startswith("INFERENCE_LATENCY")


def test_inference_is_well_inside_the_budget(tmp_path: Path) -> None:
    path = _model(tmp_path / "m.onnx")
    sig = OnnxSignal(path, file_digest(path))
    latencies = []
    for bar in _bars(500):
        sig.update(bar)
        if sig.last_latency_ns:
            latencies.append(sig.last_latency_ns)
    assert float(np.median(latencies)) < 500_000  # 500 µs budget of the document


def test_non_finite_output_is_never_traded(tmp_path: Path) -> None:
    path = _model(tmp_path / "nan.onnx", nan=True)
    sig = OnnxSignal(path, file_digest(path), allow_short=True)
    outs = [sig.update(b) for b in _bars(W + 3)]
    assert outs[W:] == [0, 0, 0] and sig.halt_reason is not None and "INFERENCE_INVALID" in sig.halt_reason
