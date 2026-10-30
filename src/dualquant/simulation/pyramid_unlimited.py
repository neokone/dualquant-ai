"""Pyramid-on-gain replay with no margin requirement (H-XAU_PYRAMID_UNLIMITED): the gestures of
the third video Roi sent on 2026-10-30. Fills at the recorded bid/ask, no latency."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

SEC = 1_000_000_000


@dataclass(frozen=True, slots=True)
class PyramidRule:
    deposit_usd: float = 5.0
    oz_per_add: float = 11.0  # 0.11 lot
    add_every_s: float = 15.0
    max_adds: int = 13
    lookback_s: float = 60.0
    goal_usd: float = 400.0


def run_pyramid(
    t_ns: np.ndarray, bid: np.ndarray, ask: np.ndarray, start: int, rule: PyramidRule
) -> tuple[str, float, int]:
    """One attempt from tick ``start``: (outcome, final equity, end tick)."""
    mid = (bid + ask) / 2
    look = int(rule.lookback_s * SEC)
    i, n = start, len(t_ns)
    while i < n:  # wait for a direction
        j = int(np.searchsorted(t_ns, t_ns[i] - look))
        if mid[i] != mid[j] and t_ns[i] - t_ns[j] >= look // 2:
            break
        i += 1
    if i >= n:
        return "end_of_data", rule.deposit_usd, n - 1
    side = 1 if mid[i] > mid[j] else -1
    exit_px = bid if side > 0 else ask
    entries = [float(ask[i] if side > 0 else bid[i])]
    last_add = int(t_ns[i])
    for k in range(i + 1, n):
        equity = rule.deposit_usd + side * sum(exit_px[k] - e for e in entries) * rule.oz_per_add
        if equity <= 0.0:
            return "wiped", 0.0, k
        if equity >= rule.goal_usd:
            return "goal", float(equity), k
        if (
            len(entries) < rule.max_adds
            and t_ns[k] - last_add >= rule.add_every_s * SEC
            and side * (exit_px[k] - entries[-1]) > 0
        ):
            entries.append(float(ask[k] if side > 0 else bid[k]))
            last_add = int(t_ns[k])
    return (
        "end_of_data",
        float(rule.deposit_usd + side * sum(exit_px[-1] - e for e in entries) * rule.oz_per_add),
        n - 1,
    )
