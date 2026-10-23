"""Level-1 inventory guard for market making (HFT document §7.1, §7.3).

A quote has no stop: the market maker's risk is inventory. Before a quote leaves, the guard
checks the worst case (position plus every open order on that side plus this one) against the
inventory limit, the size, the notional, a price collar around the mid and the order rate. It
is also the autonomous kill switch: a position beyond the kill level or a drawdown beyond its
limit latches ``halted`` and refuses everything after, until a new state is built by a person.

``check_reference`` is the Python reference; ``NativeMmGuard`` runs the Rust port
(``native/dq_core/src/mm.rs``, 11 ns per check). Both keep the same order of checks and return
the same reason, which ``tests/integration/test_mm_guard.py`` verifies on random states. The
structures are plain ``int64`` arrays so a numba loop can share them with the Rust code.
Quantities and prices are fixed point at 10^8, the collar in basis points.
"""

from __future__ import annotations

import ctypes
from dataclasses import dataclass
from enum import IntEnum

from dualquant.risk.native import SCALE, load


class MmReason(IntEnum):
    ACCEPTED = 0
    HALTED = 1
    INVALID_ORDER = 2
    ORDER_SIZE = 3
    INVENTORY = 4
    NOTIONAL = 5
    PRICE_COLLAR = 6
    ORDER_RATE = 7
    KILL_INVENTORY = 8
    KILL_DRAWDOWN = 9
    CHECK_ERROR = 10


BUY, SELL = 1, -1
_I64 = (-(2**63), 2**63 - 1)

# field order of MmLimits and MmState in mm.rs
LIMIT_FIELDS = (
    "max_order_qty",
    "max_inventory",
    "max_notional",
    "collar_bps",
    "max_orders_per_window",
    "window_ns",
    "kill_inventory",
    "kill_drawdown",
)
STATE_FIELDS = (
    "position",
    "open_buy",
    "open_sell",
    "mid",
    "equity",
    "peak_equity",
    "window_start_ns",
    "orders_in_window",
    "halted",
)
L = {name: i for i, name in enumerate(LIMIT_FIELDS)}
S = {name: i for i, name in enumerate(STATE_FIELDS)}


@dataclass(frozen=True, slots=True)
class MmLimits:
    max_order_qty: int
    max_inventory: int
    max_notional: int
    collar_bps: int
    max_orders_per_window: int
    window_ns: int
    kill_inventory: int
    kill_drawdown: int

    def as_list(self) -> list[int]:
        return [getattr(self, f) for f in LIMIT_FIELDS]


def new_state(mid: int, equity: int) -> list[int]:
    s = [0] * len(STATE_FIELDS)
    s[S["mid"]], s[S["equity"]], s[S["peak_equity"]] = mid, equity, equity
    return s


def _valid(lim: list[int]) -> bool:
    return (
        lim[L["max_order_qty"]] > 0
        and lim[L["max_inventory"]] > 0
        and lim[L["max_notional"]] > 0
        and 0 <= lim[L["collar_bps"]] <= 10_000
        and lim[L["max_orders_per_window"]] > 0
        and lim[L["window_ns"]] > 0
        and lim[L["kill_inventory"]] >= lim[L["max_inventory"]]
        and lim[L["kill_drawdown"]] > 0
    )


def guard_reference(lim: list[int], st: list[int]) -> MmReason:
    if st[S["halted"]] != 0:
        return MmReason.HALTED
    if not _valid(lim):
        st[S["halted"]] = MmReason.CHECK_ERROR
        return MmReason.CHECK_ERROR
    if abs(st[S["position"]]) > lim[L["kill_inventory"]]:
        st[S["halted"]] = MmReason.KILL_INVENTORY
        return MmReason.KILL_INVENTORY
    st[S["peak_equity"]] = max(st[S["peak_equity"]], st[S["equity"]])
    if st[S["peak_equity"]] - st[S["equity"]] > lim[L["kill_drawdown"]]:
        st[S["halted"]] = MmReason.KILL_DRAWDOWN
        return MmReason.KILL_DRAWDOWN
    return MmReason.ACCEPTED


def check_reference(lim: list[int], st: list[int], side: int, price: int, qty: int, now_ns: int) -> MmReason:  # noqa: PLR0911, PLR0917 (mirrors dq_mm_check)
    g = guard_reference(lim, st)
    if g is not MmReason.ACCEPTED:
        return g
    if side not in (BUY, SELL) or price <= 0 or qty <= 0 or st[S["mid"]] <= 0:
        return MmReason.INVALID_ORDER
    if qty > lim[L["max_order_qty"]]:
        return MmReason.ORDER_SIZE
    pos, buy, sell = st[S["position"]], st[S["open_buy"]], st[S["open_sell"]]
    worst = pos + buy + qty if side == BUY else pos - sell - qty
    if abs(worst) > lim[L["max_inventory"]]:
        return MmReason.INVENTORY
    if price * qty > lim[L["max_notional"]] * SCALE:
        return MmReason.NOTIONAL
    if abs(price - st[S["mid"]]) * 10_000 > st[S["mid"]] * lim[L["collar_bps"]]:
        return MmReason.PRICE_COLLAR
    if now_ns - st[S["window_start_ns"]] >= lim[L["window_ns"]] or now_ns < st[S["window_start_ns"]]:
        st[S["window_start_ns"]], st[S["orders_in_window"]] = now_ns, 0
    if st[S["orders_in_window"]] >= lim[L["max_orders_per_window"]]:
        return MmReason.ORDER_RATE
    key = "open_buy" if side == BUY else "open_sell"
    if st[S[key]] + qty > _I64[1]:
        return MmReason.CHECK_ERROR
    st[S[key]] += qty
    st[S["orders_in_window"]] += 1
    return MmReason.ACCEPTED


class NativeMmGuard:
    """The Rust guard over ctypes int64 arrays (``limits`` and ``state`` are shared, live)."""

    def __init__(self, limits: MmLimits, state: list[int]) -> None:
        self._lib = load()
        self.limits = (ctypes.c_int64 * len(LIMIT_FIELDS))(*limits.as_list())
        self.state = (ctypes.c_int64 * len(STATE_FIELDS))(*state)

    def guard(self) -> MmReason:
        return MmReason(self._lib.dq_mm_guard(self.limits, self.state))

    def check(self, side: int, price: int, qty: int, now_ns: int) -> MmReason:
        return MmReason(self._lib.dq_mm_check(self.limits, self.state, side, price, qty, now_ns))

    def snapshot(self) -> list[int]:
        return list(self.state)


class DualMmGuard:
    """Reference and Rust guard on the same state: both must give the same reason and leave the
    same state, otherwise both latch ``CHECK_ERROR`` (two implementations that disagree mean a
    defect, and the safe answer to a defect is no quote)."""

    def __init__(self, limits: MmLimits, state: list[int]) -> None:
        self.limits = limits.as_list()
        self.ref = list(state)
        self.native = NativeMmGuard(limits, state)
        self.divergences = 0

    def set(self, **fields: int) -> None:
        for name, value in fields.items():
            self.ref[S[name]] = value
            self.native.state[S[name]] = value

    def _agree(self, want: MmReason, got: MmReason) -> MmReason:
        if want is got and self.native.snapshot() == self.ref:
            return want
        self.divergences += 1
        self.set(halted=MmReason.CHECK_ERROR)
        return MmReason.CHECK_ERROR

    def guard(self) -> MmReason:
        return self._agree(guard_reference(self.limits, self.ref), self.native.guard())

    def check(self, side: int, price: int, qty: int, now_ns: int) -> MmReason:
        want = check_reference(self.limits, self.ref, side, price, qty, now_ns)
        return self._agree(want, self.native.check(side, price, qty, now_ns))

    @property
    def halted(self) -> int:
        return self.ref[S["halted"]]
