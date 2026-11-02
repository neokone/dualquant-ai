"""FIX 4.4 session and gold order gateway against the in-process simulated liquidity provider."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from dualquant.common.errors import ConfigurationError
from dualquant.common.events import EngineId, Side
from dualquant.config.models import DualQuantConfig
from dualquant.fix.codec import MsgType, Tag, encode
from dualquant.fix.gateway import FixOrderGateway
from dualquant.fix.session import FixSession, MemoryTransport, SeqStore, SessionEvent, SessionState
from dualquant.fix.simulator import FixAcceptorSim
from dualquant.risk.kill_switch import KillSwitch, PositionPolicy, Scope
from dualquant.risk.risk_engine import AccountState, OrderIntent, RiskEngine

B = EngineId.ENGINE_B_GOLD
S = 1_000_000_000


class Clock:
    def __init__(self) -> None:
        self.ns = 1_792_670_000 * S

    def __call__(self) -> int:
        return self.ns


class Rig:
    def __init__(self, tmp: Path, config: DualQuantConfig, *, store: Path | None = None) -> None:
        self.clock = Clock()
        self.client_end, self.lp_end = MemoryTransport.pair()
        self.lp = FixAcceptorSim(self.lp_end, clock_ns=self.clock, price=Decimal("2400.00"))
        self.events: list[SessionEvent] = []
        self.store_dir = store or tmp / "fix"
        self.session = FixSession(
            "DUALQUANT", "LP", self.client_end, SeqStore(self.store_dir), clock_ns=self.clock, heartbeat_s=30
        )
        self.switch = KillSwitch(PositionPolicy.KEEP_PROTECTIVE_STOPS)
        self.risk = RiskEngine(B, config.risk_b)
        self.gw = FixOrderGateway(
            self.session,
            self.risk,
            B,
            self.switch,
            symbol="XAU/USD",
            venue="SIM_LP",
            strategy="gold_test",
            clock_ns=self.clock,
        )
        state_cb = self.session.on_state
        assert state_cb is not None

        def record(ev: SessionEvent) -> None:
            self.events.append(ev)
            state_cb(ev)

        self.session.on_state = record

    def pump(self, rounds: int = 4) -> None:
        for _ in range(rounds):
            self.lp.pump()
            self.session.poll()

    def up(self) -> Rig:
        self.session.logon()
        self.pump()
        assert self.session.state is SessionState.ACTIVE
        return self


def intent(
    side: Side = Side.BUY, qty: str = "0.01", reduce: bool = False, ref: str = "2400.00"
) -> OrderIntent:
    stop = None if reduce else (Decimal("2390") if side is Side.BUY else Decimal("2410"))
    return OrderIntent(
        B,
        "XAU/USD.SIM",
        side,
        Decimal(qty),
        Decimal("2400.00"),
        stop,
        Decimal("0.0001"),
        reduces_exposure=reduce,
        reference_price=Decimal(ref),
    )


def account(clock: Clock) -> AccountState:
    return AccountState(B, Decimal("100"), Decimal("100"), Decimal("100"), 0, Decimal(0), 0, clock.ns - 1)


def test_logon_order_fill_and_logout(tmp_path: Path, config: DualQuantConfig) -> None:
    rig = Rig(tmp_path, config).up()
    verdict = rig.gw.submit(intent(), account(rig.clock))
    assert verdict.ok
    rig.pump()
    (order,) = rig.gw.orders.values()
    assert (
        order.status == "FILLED" and order.cum_qty == Decimal("0.01") and order.avg_px == Decimal("2400.00")
    )
    assert rig.gw.net_position() == Decimal("0.01")
    sent = [m for m in rig.lp.received if m.msg_type == MsgType.NEW_ORDER_SINGLE]
    assert sent[0].get(Tag.ORD_TYPE) == "1" and sent[0].get(Tag.TIME_IN_FORCE) == "3"
    rig.session.logout()
    rig.pump()
    assert rig.session.state is SessionState.DISCONNECTED and rig.switch.active == []  # clean logout


def test_risk_refusals_never_reach_the_venue(tmp_path: Path, config: DualQuantConfig) -> None:
    rig = Rig(tmp_path, config).up()
    big = rig.gw.submit(intent(qty="1"), account(rig.clock))  # 2,400 USD notional > 100
    collar = rig.gw.submit(intent(ref="2500"), account(rig.clock))  # 4 % from the reference
    assert big.reason_code == "RISK_NOTIONAL_LIMIT" and collar.reason_code == "RISK_PRICE_COLLAR"
    rig.pump()
    assert not [m for m in rig.lp.received if m.msg_type == MsgType.NEW_ORDER_SINGLE]


def test_kill_switch_blocks_entries_cancels_working_ones_and_allows_exits(
    tmp_path: Path, config: DualQuantConfig
) -> None:
    rig = Rig(tmp_path, config).up()
    from dualquant.fix import gateway as gw_mod

    # one filled position, a resting limit entry, then the operator trips the platform
    assert rig.gw.submit(intent(), account(rig.clock)).ok
    rig.pump()
    assert rig.gw.net_position() == Decimal("0.01")
    assert rig.gw.submit(intent(), account(rig.clock), limit_price=Decimal("2390.00")).ok
    rig.pump()
    resting = list(rig.gw.orders.values())[-1]
    assert resting.status == "NEW"
    rig.switch.trip(Scope.PLATFORM, "*", "operator stop", rig.clock.ns)
    rig.pump()
    assert resting.status == "CANCELED"
    refused = rig.gw.submit(intent(), account(rig.clock))
    assert refused.reason_code == "GATEWAY_KILL_SWITCH"
    exit_ = rig.gw.submit(intent(Side.SELL, reduce=True), account(rig.clock))
    assert exit_.ok  # reduce-only orders still go out
    assert gw_mod.REFUSED.value == "ORDER_REFUSED"


def test_sequence_gap_is_recovered_in_order_exactly_once(tmp_path: Path, config: DualQuantConfig) -> None:
    rig = Rig(tmp_path, config).up()
    rig.lp.drop_next = 1  # the "new" execution report of the next order is lost on the wire
    assert rig.gw.submit(intent(), account(rig.clock)).ok
    rig.pump(8)
    (order,) = rig.gw.orders.values()
    assert order.status == "FILLED" and order.cum_qty == Decimal("0.01")  # not double counted
    assert [m.msg_type for m in rig.lp.received].count(MsgType.RESEND_REQUEST) == 1
    assert rig.session.store.next_in == rig.lp.next_out


def test_silence_trips_the_venue_scope(tmp_path: Path, config: DualQuantConfig) -> None:
    rig = Rig(tmp_path, config).up()
    rig.lp.silent = True
    rig.clock.ns += 37 * S  # > 1.2 heartbeat: a TestRequest goes out
    rig.pump(1)
    rig.lp.pump()
    assert [m.msg_type for m in rig.lp.received][-1] == MsgType.TEST_REQUEST
    rig.clock.ns += 31 * S  # no answer within one more interval
    rig.pump(1)
    assert rig.session.state is SessionState.DISCONNECTED
    trip = rig.switch.blocking(rig.gw.context)
    assert trip is not None and trip.scope is Scope.EXCHANGE and "HEARTBEAT_LOST" in trip.reason


def test_garbled_stream_and_too_low_sequence_are_fatal(tmp_path: Path, config: DualQuantConfig) -> None:
    rig = Rig(tmp_path, config).up()
    rig.lp.send_raw(b"8=FIX.4.4\x019=5\x0135=0\x0110=000\x01")
    rig.pump(1)
    assert rig.session.state is SessionState.DISCONNECTED and "GARBLED" in rig.events[-1].reason
    rig2 = Rig(tmp_path / "b", config).up()
    low = encode("0", [(49, "LP"), (56, "DUALQUANT"), (34, "1"), (52, "20261022-12:00:00.000")])
    rig2.lp.send_raw(low)
    rig2.pump(1)
    assert "MsgSeqNum too low" in rig2.events[-1].reason
    assert rig2.switch.blocking(rig2.gw.context) is not None


def test_sequence_numbers_survive_a_restart(tmp_path: Path, config: DualQuantConfig) -> None:
    rig = Rig(tmp_path, config).up()
    assert rig.gw.submit(intent(), account(rig.clock)).ok
    rig.pump()
    out, inn = rig.session.store.next_out, rig.session.store.next_in
    store = SeqStore(tmp_path / "fix")  # a new process reads the same files
    assert (store.next_out, store.next_in) == (out, inn)
    sent_orders = [s for s in range(1, out) if store.sent(s) is not None]
    assert len(sent_orders) == 1 and store.sent(sent_orders[0])[0] == MsgType.NEW_ORDER_SINGLE  # type: ignore[index]


def test_reject_rate_trips_the_venue(tmp_path: Path, config: DualQuantConfig) -> None:
    rig = Rig(tmp_path, config).up()
    rig.lp.reject_orders = True
    for _ in range(3):
        assert rig.gw.submit(intent(), account(rig.clock)).ok
        rig.pump()
        rig.clock.ns += S
    trip = rig.switch.blocking(rig.gw.context)
    assert trip is not None and trip.reason.startswith("REJECT_RATE")
    assert rig.gw.submit(intent(), account(rig.clock)).reason_code == "GATEWAY_KILL_SWITCH"


def test_a_real_transport_is_refused(tmp_path: Path, config: DualQuantConfig) -> None:
    class TcpLike(MemoryTransport):
        simulated = False

    a, _ = MemoryTransport.pair()
    real = TcpLike(a._in, a._out)
    session = FixSession("DUALQUANT", "LP", real, SeqStore(tmp_path / "x"), clock_ns=Clock())
    with pytest.raises(ConfigurationError, match="LIVE_NOT_ENABLED"):
        FixOrderGateway(
            session,
            RiskEngine(B, config.risk_b),
            B,
            KillSwitch(PositionPolicy.FLATTEN),
            symbol="XAU/USD",
            venue="LP",
            strategy="s",
            clock_ns=Clock(),
        )


def test_counterparty_resend_request_gets_orders_as_possdup_and_admin_as_gap_fill(
    tmp_path: Path, config: DualQuantConfig
) -> None:
    rig = Rig(tmp_path, config).up()
    assert rig.gw.submit(intent(), account(rig.clock)).ok
    rig.pump()
    before = len(rig.lp.received)
    rig.lp._send(MsgType.RESEND_REQUEST, [(Tag.BEGIN_SEQ_NO, "1"), (Tag.END_SEQ_NO, "0")])
    rig.pump()
    replay = rig.lp.received[before:]
    kinds = [(m.msg_type, m.get(Tag.POSS_DUP_FLAG), m.get(Tag.GAP_FILL_FLAG)) for m in replay]
    assert kinds[0] == (MsgType.SEQUENCE_RESET, "Y", "Y")  # logon is admin: gap filled
    order = next(m for m in replay if m.msg_type == MsgType.NEW_ORDER_SINGLE)
    assert order.get(Tag.POSS_DUP_FLAG) == "Y" and order.get(Tag.ORIG_SENDING_TIME) is not None
    assert len(rig.lp.orders) == 1  # the venue ignores the duplicate: one order only


def test_an_exit_can_never_open_or_flip_a_position(tmp_path: Path, config: DualQuantConfig) -> None:
    rig = Rig(tmp_path, config).up()
    flat = rig.gw.submit(intent(Side.SELL, reduce=True), account(rig.clock))
    assert flat.reason_code == "GATEWAY_REDUCE_EXCEEDS_POSITION"  # no position: a "reduce" would go short
    assert rig.gw.submit(intent(), account(rig.clock)).ok
    rig.pump()
    wrong_side = rig.gw.submit(intent(Side.BUY, reduce=True), account(rig.clock))
    too_big = rig.gw.submit(intent(Side.SELL, qty="0.02", reduce=True), account(rig.clock))
    assert wrong_side.reason_code == too_big.reason_code == "GATEWAY_REDUCE_EXCEEDS_POSITION"
    assert rig.gw.submit(intent(Side.SELL, reduce=True), account(rig.clock), limit_price=Decimal("2500")).ok
    rig.pump()
    twice = rig.gw.submit(intent(Side.SELL, reduce=True), account(rig.clock))
    assert twice.reason_code == "GATEWAY_REDUCE_EXCEEDS_POSITION"  # the working exit already covers it
    sells = [m for m in rig.lp.received if m.msg_type == MsgType.NEW_ORDER_SINGLE and m.get(Tag.SIDE) == "2"]
    assert len(sells) == 1
