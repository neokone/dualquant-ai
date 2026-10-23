"""The Rust inventory guard agrees with the Python reference, reason and state, on every call."""

from __future__ import annotations

import os
import random

import pytest

from dualquant.risk.mm_guard import (
    BUY,
    SELL,
    MmLimits,
    MmReason,
    NativeMmGuard,
    S,
    check_reference,
    guard_reference,
    new_state,
)
from dualquant.risk.native import SCALE, native_available

pytestmark = pytest.mark.skipif(
    not native_available() and os.environ.get("DQ_REQUIRE_NATIVE") != "1", reason="native core not built"
)

LIMITS = MmLimits(
    max_order_qty=SCALE,
    max_inventory=10 * SCALE,
    max_notional=100_000 * SCALE,
    collar_bps=50,
    max_orders_per_window=20,
    window_ns=1_000_000_000,
    kill_inventory=12 * SCALE,
    kill_drawdown=50 * SCALE,
)


def test_differential_random_sequences() -> None:
    rng = random.Random(20261023)
    edges = [0, 1, -1, SCALE, 2**62, -(2**62), 2**63 - 1, -(2**63)]
    calls = 0
    for _ in range(400):
        lim = LIMITS.as_list()
        if rng.random() < 0.1:
            lim[rng.randrange(len(lim))] = rng.choice(edges)
        ref = new_state(60_000 * SCALE, 1_000 * SCALE)
        native = NativeMmGuard(MmLimits(*lim), ref)
        now = 0
        for _ in range(60):
            now += rng.choice([1, 10_000_000, 400_000_000, -5])
            if rng.random() < 0.3:  # a fill or a mark-to-market moves the state
                pos = rng.randint(-14, 14) * SCALE // rng.choice([1, 2, 4])
                eq = (1_000 + rng.uniform(-80, 20)) * SCALE
                for st in (ref, native.state):
                    st[S["position"]] = pos
                    st[S["equity"]] = int(eq)
                    st[S["open_buy"]] = max(0, st[S["open_buy"]] - SCALE)
            if rng.random() < 0.05:
                edge = rng.choice(edges)
                for st in (ref, native.state):
                    st[S["position"]] = edge
            side = rng.choice([BUY, SELL, BUY, SELL, 0])
            price = rng.choice([60_000, 60_200, 60_400, 59_600, 0]) * SCALE + rng.randint(-10, 10)
            qty = rng.choice([SCALE, SCALE // 2, 2 * SCALE, 0, 2**63 - 1])
            if rng.random() < 0.3:
                want, got = guard_reference(lim, ref), native.guard()
            else:
                want, got = (
                    check_reference(lim, ref, side, price, qty, now),
                    native.check(side, price, qty, now),
                )
            assert got == want
            assert native.snapshot() == ref
            calls += 1
    assert calls == 24_000


def test_open_orders_count_and_kill_switch_latches() -> None:
    st = new_state(60_000 * SCALE, 1_000 * SCALE)
    g = NativeMmGuard(LIMITS, st)
    for _ in range(10):
        assert g.check(BUY, 60_000 * SCALE, SCALE, 1) is MmReason.ACCEPTED
    assert g.check(BUY, 60_000 * SCALE, SCALE, 2) is MmReason.INVENTORY  # 10 open, none filled
    assert g.check(SELL, 60_400 * SCALE, SCALE, 3) is MmReason.PRICE_COLLAR
    g.state[S["equity"]] = 940 * SCALE
    assert g.guard() is MmReason.KILL_DRAWDOWN
    g.state[S["equity"]] = 2_000 * SCALE
    assert g.check(SELL, 60_000 * SCALE, SCALE, 4) is MmReason.HALTED
