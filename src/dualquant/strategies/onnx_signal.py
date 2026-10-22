"""ONNX Runtime signal with a pinned model and a latency budget (HFT document §6.2).

The model is a pre-trained, frozen ``.onnx`` file; its SHA-256 must match the digest given by
the caller (the research registry entry that validated it), or loading is refused. Features
are the last ``window`` log returns of closed bars, written into one preallocated float32
buffer: the hot path allocates no array of its own.

Determinism comes first. The decision depends only on the bars, never on timing, so a backtest,
a paper session and its replay agree. Timing is supervised separately: an inference slower
than ``budget_ns`` is counted, and ``max_budget_misses`` in a row set ``halt_reason``, which the
paper loop turns into a STRATEGY kill-switch trip (journaled, so replays stay identical). A
non-finite score is never traded: the target is flat and ``halt_reason`` is set at once.

Engines run the session on one thread (``intra_op_num_threads=1``), so inference never competes
with the trading loop for cores beyond the one it is pinned to.
"""

from __future__ import annotations

import hashlib
import math
import time
from pathlib import Path

import numpy as np

from dualquant.common.errors import ModelError
from dualquant.strategies.signals import BarView


def file_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class OnnxSignal:
    family = "ML_ONNX"

    def __init__(
        self,
        model_path: Path,
        expected_sha256: str,
        *,
        threshold: float = 0.0,
        allow_short: bool = False,
        budget_ns: int = 500_000,  # 500 µs (document §6.2)
        max_budget_misses: int = 3,
    ) -> None:
        import onnxruntime as ort  # noqa: PLC0415 (optional heavy dependency, loaded on use)

        digest = file_digest(model_path)
        if digest != expected_sha256:
            raise ModelError("MODEL_DIGEST_MISMATCH", f"{model_path.name}: {digest[:16]} != pinned")
        if budget_ns <= 0 or max_budget_misses < 1 or threshold < 0:
            raise ValueError("budget_ns > 0, max_budget_misses >= 1 and threshold >= 0 required")
        options = ort.SessionOptions()
        options.intra_op_num_threads = 1
        options.inter_op_num_threads = 1
        options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        self._session = ort.InferenceSession(str(model_path), options, providers=["CPUExecutionProvider"])
        inputs, outputs = self._session.get_inputs(), self._session.get_outputs()
        if len(inputs) != 1 or len(outputs) != 1:
            raise ModelError("MODEL_SIGNATURE", "expected one input and one output")
        shape = inputs[0].shape
        if (
            len(shape) != 2
            or not isinstance(shape[1], int)
            or shape[1] < 1
            or inputs[0].type != "tensor(float)"
        ):
            raise ModelError("MODEL_SIGNATURE", f"input must be float32 [batch, window], got {shape}")
        self.window = shape[1]
        self._input_name, self._output_name = inputs[0].name, outputs[0].name
        self._x = np.zeros((1, self.window), dtype=np.float32)  # preallocated feature buffer
        self._feed = {self._input_name: self._x}
        self._prev_close: float | None = None
        self._filled = 0
        self.digest, self.threshold, self.allow_short = digest, threshold, allow_short
        self.budget_ns, self.max_budget_misses = budget_ns, max_budget_misses
        self.name = f"onnx_{digest[:12]}"
        self.last_latency_ns = 0
        self.budget_misses = 0  # consecutive
        self.halt_reason: str | None = None

    def params(self) -> dict[str, float | int | bool]:
        return {
            "window": self.window,
            "threshold": self.threshold,
            "allow_short": self.allow_short,
            "budget_ns": self.budget_ns,
            "model_sha256_prefix": int(self.digest[:12], 16),
        }

    def update(self, bar: BarView) -> int | None:
        prev, self._prev_close = self._prev_close, bar.close
        if prev is None or prev <= 0 or bar.close <= 0:
            return None
        self._x[0, :-1] = self._x[0, 1:]  # shift in place: no new array
        self._x[0, -1] = math.log(bar.close / prev)
        self._filled = min(self._filled + 1, self.window)
        if self._filled < self.window:
            return None
        start = time.perf_counter_ns()
        (out,) = self._session.run([self._output_name], self._feed)
        self.last_latency_ns = time.perf_counter_ns() - start
        self._supervise_latency()
        score = float(np.asarray(out).reshape(-1)[0])
        if not math.isfinite(score):
            self.halt_reason = self.halt_reason or "INFERENCE_INVALID: non-finite model output"
            return 0
        if score > self.threshold:
            return 1
        if score < -self.threshold and self.allow_short:
            return -1
        return 0

    def _supervise_latency(self) -> None:
        if self.last_latency_ns <= self.budget_ns:
            self.budget_misses = 0
            return
        self.budget_misses += 1
        if self.budget_misses >= self.max_budget_misses and self.halt_reason is None:
            self.halt_reason = (
                f"INFERENCE_LATENCY: {self.budget_misses} inferences over {self.budget_ns / 1e3:.0f} µs"
                f" in a row (last {self.last_latency_ns / 1e3:.0f} µs)"
            )
