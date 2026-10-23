"""Market-making quotes over FIX: the inventory guard sees every open quote, a kill trips the
strategy scope and cancels every working quote, resting quotes fill at their own price."""

from __future__ import annotations

import os
from decimal import Decimal
from pathlib import Path

import pytest

from dualquant.common.events import Side
from dualquant.config.models import DualQuantConfig
from dualquant.fix.codec import Tag
from dualquant.fix.gateway import FixOrderGateway
from dualquant.risk.kill_switch import Scope
from dualquant.risk.mm_guard import DualMmGuard, MmLimits, MmReason, S, new_state
from dualquant.risk.native import SCALE, native_available
from tests.integration.test_fix_gateway import Rig, account, intent

pytestmark = pytest.mark.skipif(
    not native_available() and os.environ.get("DQ_REQUIRE_NATIVE") != "1", reason="native core not built"
)

LIMITS = MmLimits(
    max_order_qty=SCALE // 100,  # 0.01 oz
    max_inventory=3 * SCALE // 100,
    max_notional=1_000 * SCALE,
    collar_bps=20,
    max_orders_per_window=10,
    window_ns=1_000_000_000,
    kill_inventory=4 * SCALE // 100,
    kill_drawdown=5 * SCALE,
)


def quoting_rig(tmp: Path, config: DualQuantConfig) -> tuple[Rig, FixOrderGateway, DualMmGuard]:
    rig = Rig(tmp, config)
    guard = DualMmGuard(LIMITS, new_state(2400 * SCALE, 1_000 * SCALE))
    rig.gw.mm_guard = guard
    return rig.up(), rig.gw, guard


def test_quotes_are_post_only_and_counted_until_filled(tmp_path: Path, config: DualQuantConfig) -> None:
    rig, gw, guard = quoting_rig(tmp_path, config)
    for px in ("2399.90", "2399.80", "2399.70"):
        assert gw.submit_quote(Side.BUY, Decimal("0.01"), Decimal(px)).ok
    rig.pump()
    refused = gw.submit_quote(Side.BUY, Decimal("0.01"), Decimal("2399.60"))
    assert not refused.ok and refused.detail == "INVENTORY"  # three open, none filled yet
    sent = [m for m in rig.lp.received if m.get(Tag.CL_ORD_ID, "").startswith("Q-")]
    assert all(m.get(Tag.EXEC_INST) == "6" and m.get(Tag.ORD_TYPE) == "2" for m in sent)
    assert rig.lp.cross_quotes(Decimal("2399.70"), Decimal("2399.85")) == 1  # someone offers at 2399.85
    rig.pump()
    filled = [o for o in gw.orders.values() if o.status == "FILLED"]
    assert len(filled) == 1 and filled[0].avg_px == Decimal("2399.90")  # its own limit, not the mid
    assert guard.ref[S["position"]] == SCALE // 100
    assert guard.ref[S["open_buy"]] == 2 * SCALE // 100
    assert guard.divergences == 0


def test_inventory_kill_cancels_every_quote(tmp_path: Path, config: DualQuantConfig) -> None:
    rig, gw, guard = quoting_rig(tmp_path, config)
    for px in ("2399.90", "2399.80", "2399.70"):
        assert gw.submit_quote(Side.BUY, Decimal("0.01"), Decimal(px)).ok
    assert gw.submit_quote(Side.SELL, Decimal("0.01"), Decimal("2400.10")).ok
    rig.pump()
    rig.lp.cross_quotes(Decimal("2399.50"), Decimal("2399.60"))  # the market runs through all bids
    rig.pump()
    assert guard.ref[S["position"]] == 3 * SCALE // 100
    # an order outside the quoting loop adds 0.02 oz: 0.05 oz is beyond the 0.04 kill level
    assert gw.submit(intent(qty="0.02"), account(rig.clock)).ok
    rig.pump()
    assert gw.mark(Decimal("2399.55"), Decimal("999")) is MmReason.KILL_INVENTORY
    rig.pump()
    trip = rig.switch.blocking(gw.context)
    assert trip is not None and trip.scope is Scope.STRATEGY and "KILL_INVENTORY" in trip.reason
    assert all(not o.is_open for o in gw.orders.values())  # the resting ask was cancelled
    after = gw.submit_quote(Side.SELL, Decimal("0.01"), Decimal("2399.60"))
    assert not after.ok and after.reason_code == "GATEWAY_KILL_SWITCH"


def test_drawdown_kill_and_unrepresentable_price(tmp_path: Path, config: DualQuantConfig) -> None:
    rig, gw, _ = quoting_rig(tmp_path, config)
    bad = gw.submit_quote(Side.BUY, Decimal("0.01"), Decimal("2399.123456789"))
    assert not bad.ok and bad.reason_code == "GATEWAY_MM_UNREPRESENTABLE"
    assert gw.mark(Decimal("2400"), Decimal("994")) is MmReason.KILL_DRAWDOWN
    assert rig.switch.blocking(gw.context) is not None


def test_quotes_need_the_guard(tmp_path: Path, config: DualQuantConfig) -> None:
    rig = Rig(tmp_path, config).up()
    res = rig.gw.submit_quote(Side.BUY, Decimal("0.01"), Decimal("2399.90"))
    assert not res.ok and res.reason_code == "GATEWAY_NO_MM_GUARD"
