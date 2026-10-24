from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from dualquant.common.errors import RiskError
from dualquant.common.events import EngineId, Side
from dualquant.config.models import DualQuantConfig
from dualquant.live.modes import (
    GATE_EVIDENCE,
    SIMULATION_MODES,
    Environment,
    Evidence,
    ExecutionMode,
    GateEvidence,
    LivePolicy,
    ModeController,
)
from dualquant.live.orders import ALLOWED, ClientOrderIds, LiveOrder, OrderState, OrderStateError
from dualquant.live.router import AccountAuthorization, LiveIntent, LiveRouter, RouterSettings
from dualquant.live.venue import (
    Ack,
    InstrumentRules,
    OrderRequest,
    OrderStatus,
    Position,
    VenueError,
    VenueErrorKind,
)
from dualquant.paper.journal import Journal
from dualquant.risk.kill_switch import KillSwitch, PositionPolicy, RejectWindow, Scope
from dualquant.risk.risk_engine import AccountState, OrderIntent, RiskEngine

A = EngineId.ENGINE_A_CRYPTO
NOW = 1_800_000_000_000_000_000
S = 1_000_000_000
INST = "BTC-USDT-SWAP"
RULES = InstrumentRules(
    INST, Decimal("0.1"), Decimal("0.01"), Decimal("0.01"), Decimal("1000"), Decimal("0.01"), True
)
VERSION = "abc123"
_OPEN: list[Journal] = []


@pytest.fixture(autouse=True)
def _close_journals() -> Any:
    yield
    while _OPEN:
        _OPEN.pop().close()


class FakeVenue:
    """A venue double: orders live in a dict; ``mode`` scripts what ``place`` does."""

    venue = "OKX"

    def __init__(self, environment: Environment = Environment.TESTNET) -> None:
        self.environment = environment
        self.orders: dict[str, OrderStatus] = {}
        self.pos: dict[str, Decimal] = {}
        self.mode = "ok"
        self.place_calls: list[OrderRequest] = []
        self.on_place: Any = None
        self.now = NOW
        self.n = 0

    def place(self, request: OrderRequest) -> Ack:
        self.place_calls.append(request)
        if self.on_place:
            self.on_place(request)
        if self.mode == "reject":
            raise VenueError(VenueErrorKind.REJECTED, "51008", "insufficient balance")
        if self.mode == "auth":
            raise VenueError(VenueErrorKind.AUTH, "50113", "invalid signature")
        if self.mode == "lost":  # never reached the matching engine
            raise VenueError(VenueErrorKind.UNKNOWN_OUTCOME, "NO_RESPONSE", "timeout")
        self.n += 1
        self.orders[request.client_order_id] = OrderStatus(
            request.client_order_id,
            f"v{self.n}",
            request.instrument_id,
            OrderState.ACKNOWLEDGED,
            request.size,
            Decimal(0),
            None,
            Decimal(0),
            "USDT",
            self.now,
            "live",
        )
        if self.mode == "timeout_after_accept":
            raise VenueError(VenueErrorKind.UNKNOWN_OUTCOME, "50004", "endpoint request timeout")
        return Ack(request.client_order_id, f"v{self.n}", self.now)

    def fill(self, cid: str, qty: str, price: str = "60000") -> None:
        o = self.orders[cid]
        filled = Decimal(qty)
        state = OrderState.FILLED if filled == o.size else OrderState.PARTIALLY_FILLED
        delta = filled - o.filled_size
        self.pos[o.instrument_id] = self.pos.get(o.instrument_id, Decimal(0)) + delta
        venue_state = "filled" if state is OrderState.FILLED else "partially_filled"
        self.orders[cid] = replace(
            o, state=state, filled_size=filled, avg_price=Decimal(price), venue_state=venue_state
        )

    def get_order(self, instrument_id: str, client_order_id: str) -> OrderStatus:
        if client_order_id not in self.orders:
            raise VenueError(VenueErrorKind.NOT_FOUND, "51603", "Order does not exist")
        return self.orders[client_order_id]

    def cancel(self, instrument_id: str, client_order_id: str) -> None:
        o = self.orders[client_order_id]
        if o.state in (OrderState.FILLED, OrderState.CANCELED):
            raise VenueError(VenueErrorKind.REJECTED, "51400", "cancellation failed")
        self.orders[client_order_id] = replace(o, state=OrderState.CANCELED, venue_state="canceled")

    def open_orders(self) -> list[OrderStatus]:
        live = (OrderState.ACKNOWLEDGED, OrderState.PARTIALLY_FILLED)
        return [o for o in self.orders.values() if o.state in live]

    def positions(self) -> list[Position]:
        return [Position(k, v, None) for k, v in self.pos.items() if v]

    def instrument_rules(self, instrument_id: str) -> InstrumentRules:
        if instrument_id != INST:
            raise VenueError(VenueErrorKind.REJECTED, "INSTRUMENT", instrument_id)
        return RULES

    def server_time_ns(self) -> int:
        return self.now


def gate(tmp_path: Path, target: ExecutionMode, **kw: Any) -> GateEvidence:
    evidence = []
    for kind in GATE_EVIDENCE[target]:
        path = tmp_path / "evidence" / f"{kind}.json"
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps({"kind": kind}))
        evidence.append(
            Evidence(kind, f"evidence/{kind}.json", hashlib.sha256(path.read_bytes()).hexdigest())
        )
    return GateEvidence(VERSION, tuple(evidence), **kw)


class Rig:
    def __init__(self, tmp_path: Path, config: DualQuantConfig, *, venue: FakeVenue | None = None) -> None:
        self.tmp = tmp_path
        self.journal = Journal(tmp_path / "live.jsonl")
        _OPEN.append(self.journal)
        self.controller = ModeController(LivePolicy(VERSION), self.journal, tmp_path)
        self.venue = venue or FakeVenue()
        self.kill = KillSwitch(PositionPolicy.KEEP_PROTECTIVE_STOPS)
        self.settings = RouterSettings(trade_mode="cross")
        self.config = config
        self.router = self.make_router()

    def make_router(self, history: list[dict[str, Any]] | None = None) -> LiveRouter:
        lim = self.config.risk_a
        return LiveRouter(
            authorization=AccountAuthorization(
                "tenant1", "acct1", "OKX", frozenset({Environment.TESTNET}), True, frozenset({INST})
            ),
            adapter=self.venue,
            controller=self.controller,
            risk=RiskEngine(A, lim),
            kill_switch=self.kill,
            journal=self.journal,
            settings=self.settings,
            rejects=RejectWindow(lim.max_order_rejects, lim.reject_window_ns),
            session_start_ns=NOW,
            history=history or [],
        )

    def reconcile(self, now_ns: int, skew_ns: int = 0) -> Any:
        self.venue.now = now_ns + skew_ns
        return self.router.reconcile(now_ns)

    def to_testnet(self) -> None:
        self.controller.transition(
            ExecutionMode.TESTNET,
            "roi",
            "demo plumbing test",
            NOW,
            gate=gate(self.tmp, ExecutionMode.TESTNET),
        )


def intent(**kw: Any) -> LiveIntent:
    size = kw.pop("size", Decimal("0.01"))
    side = kw.pop("side", Side.BUY)
    price = kw.pop("price", Decimal("60000"))
    reduce = kw.pop("reduce_only", False)
    stop = Decimal("59900") if side is Side.BUY else Decimal("60100")
    risk = OrderIntent(
        A,
        INST,
        side,
        size * RULES.contract_value,
        price,
        None if reduce else stop,
        Decimal("0.0005"),
        reduces_exposure=reduce,
        reference_price=price,
    )
    base = LiveIntent(A, INST, side, size, price, "post_only", reduce, "unit test", risk)
    return replace(base, **kw)


def account() -> AccountState:
    return AccountState(A, Decimal("20"), Decimal("20"), Decimal("20"), 0, Decimal(0), 0, NOW - 1)


@pytest.fixture
def rig(tmp_path: Path, config: DualQuantConfig) -> Rig:
    return Rig(tmp_path, config)


# modes --------------------------------------------------------------------------------------------


@pytest.mark.parametrize("mode", sorted(SIMULATION_MODES))
def test_simulation_modes_never_reach_the_adapter(rig: Rig, mode: ExecutionMode) -> None:
    if mode is not ExecutionMode.SHADOW:
        rig.controller.transition(mode, "roi", "test", NOW)
    for reduce in (False, True):
        res = rig.router.submit(intent(reduce_only=reduce), account(), NOW)
        assert not res.ok and res.reason_code == "LIVE_MODE_FORBIDS"
    assert rig.venue.place_calls == []


def test_adapter_of_another_environment_is_refused(tmp_path: Path, config: DualQuantConfig) -> None:
    rig = Rig(tmp_path, config, venue=FakeVenue(Environment.PRODUCTION))
    rig.to_testnet()
    rig.reconcile(NOW)
    res = rig.router.submit(intent(), account(), NOW)
    assert res.reason_code == "LIVE_ENVIRONMENT_MISMATCH"
    assert rig.venue.place_calls == []


def test_testnet_gate_requires_pinned_evidence_and_version(rig: Rig) -> None:
    with pytest.raises(RiskError, match="GATE_MISSING"):
        rig.controller.transition(ExecutionMode.TESTNET, "roi", "x", NOW)
    g = gate(rig.tmp, ExecutionMode.TESTNET)
    with pytest.raises(RiskError, match="GATE_VERSION"):
        rig.controller.transition(ExecutionMode.TESTNET, "roi", "x", NOW, gate=replace(g, code_version="old"))
    (rig.tmp / g.evidence[0].path).write_text("edited after review")
    with pytest.raises(RiskError, match="GATE_EVIDENCE_CHANGED"):
        rig.controller.transition(ExecutionMode.TESTNET, "roi", "x", NOW, gate=g)
    outside = replace(g, evidence=(replace(g.evidence[0], path="../outside.json"),))
    with pytest.raises(RiskError, match="GATE_EVIDENCE_MISSING"):
        rig.controller.transition(ExecutionMode.TESTNET, "roi", "x", NOW, gate=outside)
    with pytest.raises(RiskError, match="MODE_NO_OPERATOR"):
        rig.controller.transition(ExecutionMode.TESTNET, " ", "x", NOW, gate=g)
    assert rig.controller.mode is ExecutionMode.SHADOW


def test_production_is_disabled_by_default_and_needs_an_accepted_hypothesis(rig: Rig) -> None:
    rig.to_testnet()
    g = gate(rig.tmp, ExecutionMode.LIVE_CANARY, hypothesis_id="H-X", account_consent_ns=NOW - S)
    with pytest.raises(RiskError, match="MODE_VENUE_NOT_FLAT"):
        rig.controller.transition(ExecutionMode.LIVE_CANARY, "roi", "x", NOW, gate=g)
    with pytest.raises(RiskError, match="LIVE_DISABLED"):
        rig.controller.transition(
            ExecutionMode.LIVE_CANARY, "roi", "x", NOW, gate=g, venue_flat=True, reconciled=True
        )
    with pytest.raises(RiskError, match="MODE_TRANSITION_REFUSED"):
        rig.controller.transition(ExecutionMode.LIVE, "roi", "x", NOW, gate=g)

    def live_controller(status: str) -> ModeController:
        policy = LivePolicy(VERSION, live_enabled=True, hypotheses={"H-X": status})
        c = ModeController(policy, rig.journal, rig.tmp)
        c.transition(ExecutionMode.TESTNET, "roi", "x", NOW, gate=gate(rig.tmp, ExecutionMode.TESTNET))
        return c

    with pytest.raises(RiskError, match="GATE_HYPOTHESIS"):
        live_controller("REJECTED").transition(
            ExecutionMode.LIVE_CANARY, "roi", "x", NOW, gate=g, venue_flat=True, reconciled=True
        )
    c = live_controller("ACCEPTED_FOR_NEXT_PHASE")
    with pytest.raises(RiskError, match="GATE_CONSENT"):
        c.transition(
            ExecutionMode.LIVE_CANARY,
            "roi",
            "x",
            NOW,
            gate=replace(g, account_consent_ns=None),
            venue_flat=True,
            reconciled=True,
        )
    missing = replace(g, evidence=g.evidence[:-1])
    with pytest.raises(RiskError, match="GATE_EVIDENCE_MISSING"):
        c.transition(
            ExecutionMode.LIVE_CANARY, "roi", "x", NOW, gate=missing, venue_flat=True, reconciled=True
        )
    c.transition(ExecutionMode.LIVE_CANARY, "roi", "canary", NOW, gate=g, venue_flat=True, reconciled=True)
    assert c.state() == (ExecutionMode.LIVE_CANARY, Environment.PRODUCTION)
    assert c.history[-1].detail["hypothesis_id"] == "H-X"


def test_pause_stop_resume_and_restart(rig: Rig) -> None:
    rig.to_testnet()
    rig.controller.emergency_stop("watchdog", NOW)
    assert rig.controller.state() == (ExecutionMode.EMERGENCY_STOP, Environment.TESTNET)
    with pytest.raises(RiskError, match="MODE_NOT_RECONCILED"):
        rig.controller.transition(ExecutionMode.LIVE_PAUSED, "roi", "x", NOW)
    rig.controller.transition(ExecutionMode.LIVE_PAUSED, "roi", "x", NOW, reconciled=True)
    with pytest.raises(RiskError, match="MODE_VENUE_NOT_FLAT"):
        rig.controller.transition(ExecutionMode.SHADOW, "roi", "x", NOW, reconciled=True)
    with pytest.raises(RiskError, match="MODE_NOT_RECONCILED"):
        rig.controller.transition(
            ExecutionMode.TESTNET, "roi", "x", NOW, gate=gate(rig.tmp, ExecutionMode.TESTNET)
        )
    rig.controller.transition(
        ExecutionMode.TESTNET,
        "roi",
        "resume",
        NOW,
        gate=gate(rig.tmp, ExecutionMode.TESTNET),
        reconciled=True,
    )
    # a restart never resumes submitting
    restarted = ModeController(LivePolicy(VERSION), rig.journal, rig.tmp)
    restarted.restore(rig.controller.mode, rig.controller.environment, NOW + S)
    assert restarted.state() == (ExecutionMode.LIVE_PAUSED, Environment.TESTNET)
    kinds = [r["body"]["to_mode"] for r in rig.journal.records("MODE_TRANSITION")]
    assert kinds[-1] == "LIVE_PAUSED" and "EMERGENCY_STOP" in kinds


# order lifecycle ----------------------------------------------------------------------------------


def new_order(qty: str = "1") -> LiveOrder:
    return LiveOrder(
        "c1", "t", "a", "OKX", INST, Side.BUY, Decimal(qty), Decimal(1), "limit", False, NOW, "r"
    )


@given(st.lists(st.sampled_from(list(OrderState)), max_size=12))
def test_only_table_transitions_are_accepted(path: list[OrderState]) -> None:
    order = new_order()
    for to in path:
        filled: Decimal | None = None
        if to is OrderState.FILLED:
            filled = Decimal(1)
        elif to is OrderState.PARTIALLY_FILLED:
            if order.filled_qty >= Decimal("0.9"):
                continue
            filled = order.filled_qty + Decimal("0.1")
        allowed = to in ALLOWED[order.state] and not (to is OrderState.REJECTED and order.filled_qty > 0)
        before = order.state
        try:
            order.advance(to, NOW, "t", filled_qty=filled)
        except OrderStateError:
            assert not allowed
            assert order.state is before
        else:
            assert allowed
            assert order.history[-1].from_state is before


def test_fills_never_shrink_or_exceed() -> None:
    order = new_order()
    order.advance(OrderState.RISK_APPROVED, NOW, "r")
    order.advance(OrderState.SUBMITTING, NOW, "s")
    order.advance(OrderState.PARTIALLY_FILLED, NOW, "p", filled_qty=Decimal("0.5"))
    with pytest.raises(OrderStateError, match="ORDER_FILL_IMPOSSIBLE"):
        order.advance(OrderState.PARTIALLY_FILLED, NOW, "p", filled_qty=Decimal("0.4"))
    with pytest.raises(OrderStateError, match="ORDER_FILL_IMPOSSIBLE"):
        order.advance(OrderState.FILLED, NOW, "f", filled_qty=Decimal("1.5"))
    with pytest.raises(OrderStateError, match="ORDER_TRANSITION_IMPOSSIBLE"):
        order.advance(OrderState.REJECTED, NOW, "x")
    order.advance(OrderState.CANCELED, NOW, "c")
    assert order.open_qty == 0 and order.filled_qty == Decimal("0.5")
    assert LiveOrder.from_record(json.loads(json.dumps(order.record()))).record() == order.record()


def test_client_order_ids_are_unique_short_and_alphanumeric() -> None:
    ids = ClientOrderIds(NOW)
    got = [ids.next() for _ in range(5000)]
    assert len(set(got)) == len(got)
    assert all(len(c) <= 32 and c.isalnum() for c in got)
    again = ClientOrderIds(NOW, used=set(got))
    assert not set(got) & {again.next() for _ in range(100)}


# router -------------------------------------------------------------------------------------------


def test_entry_needs_a_recent_clean_reconciliation(rig: Rig) -> None:
    rig.to_testnet()
    assert rig.router.submit(intent(), account(), NOW).reason_code == "LIVE_NOT_RECONCILED"
    assert rig.reconcile(NOW).clean
    late = NOW + rig.settings.max_reconcile_age_ns + 1
    assert rig.router.submit(intent(), account(), late).reason_code == "LIVE_NOT_RECONCILED"
    assert rig.venue.place_calls == []


def test_round_trip_with_partial_fills_and_reconciliation(rig: Rig) -> None:
    rig.to_testnet()
    rig.reconcile(NOW)

    def write_ahead(req: OrderRequest) -> None:
        last = list(rig.journal.records("LIVE_ORDER"))[-1]["body"]
        assert last["client_order_id"] == req.client_order_id and last["state"] == "SUBMITTING"

    rig.venue.on_place = write_ahead
    res = rig.router.submit(intent(size=Decimal("0.05")), account(), NOW)
    assert res.ok and res.value is not None
    order = res.value
    assert order.state is OrderState.ACKNOWLEDGED and order.venue_order_id == "v1"
    req = rig.venue.place_calls[0]
    assert req.expires_ns == NOW + rig.settings.request_ttl_ns and req.trade_mode == "cross"
    rig.venue.fill(order.client_order_id, "0.02")
    rig.router.refresh(order.client_order_id, NOW + S)
    assert order.state is OrderState.PARTIALLY_FILLED and order.filled_qty == Decimal("0.02")
    assert rig.reconcile(NOW + 2 * S).clean
    rig.venue.fill(order.client_order_id, "0.05")
    rig.router.refresh(order.client_order_id, NOW + 3 * S)
    assert order.state is OrderState.FILLED
    rep = rig.reconcile(NOW + 4 * S)
    assert rep.clean and rig.router.expected_positions() == {INST: Decimal("0.05")}
    assert not rig.router.venue_flat


def test_timeout_never_resends_and_blocks_entries_until_resolved(rig: Rig) -> None:
    rig.to_testnet()
    rig.reconcile(NOW)
    rig.venue.mode = "timeout_after_accept"
    res = rig.router.submit(intent(), account(), NOW)
    assert res.reason_code == "LIVE_ORDER_UNKNOWN"
    cid = rig.venue.place_calls[0].client_order_id
    assert rig.router.orders[cid].state is OrderState.UNKNOWN_NEEDS_RECONCILIATION
    rig.venue.mode = "ok"
    assert rig.router.submit(intent(), account(), NOW).reason_code == "LIVE_UNRESOLVED_ORDERS"
    assert len(rig.venue.place_calls) == 1
    # the order did reach the venue: reconciliation finds it, no duplicate was ever sent
    rep = rig.reconcile(NOW + S)
    assert rep.clean and rig.router.orders[cid].state is OrderState.ACKNOWLEDGED
    assert rig.router.submit(intent(), account(), NOW + S).ok
    assert len({r.client_order_id for r in rig.venue.place_calls}) == 2


def test_lost_request_is_declared_never_placed_only_after_its_deadline(rig: Rig) -> None:
    rig.to_testnet()
    rig.reconcile(NOW)
    rig.venue.mode = "lost"
    rig.router.submit(intent(), account(), NOW)
    cid = rig.venue.place_calls[0].client_order_id
    order = rig.router.refresh(cid, NOW + rig.settings.request_ttl_ns)
    assert order.state is OrderState.UNKNOWN_NEEDS_RECONCILIATION
    deadline = NOW + rig.settings.request_ttl_ns + rig.settings.not_found_grace_ns
    order = rig.router.refresh(cid, deadline + 1)
    assert order.state is OrderState.REJECTED
    assert "NOT_FOUND_AFTER_DEADLINE" in order.history[-1].reason


def test_rejections_trip_the_account_but_reduce_only_still_passes(rig: Rig) -> None:
    rig.to_testnet()
    rig.reconcile(NOW)
    rig.venue.mode = "reject"
    for k in range(rig.config.risk_a.max_order_rejects):
        assert rig.router.submit(intent(), account(), NOW + k).reason_code == "LIVE_VENUE_REJECTED"
    assert rig.kill.blocking([(Scope.ACCOUNT, "acct1")]) is not None
    rig.venue.mode = "ok"
    assert rig.router.submit(intent(), account(), NOW + 10).reason_code == "LIVE_KILL_SWITCH"
    exit_order = intent(side=Side.SELL, reduce_only=True)
    assert rig.router.submit(exit_order, account(), NOW + 11).ok


def test_auth_failure_stops_the_session(rig: Rig) -> None:
    rig.to_testnet()
    rig.reconcile(NOW)
    rig.venue.mode = "auth"
    rig.router.submit(intent(), account(), NOW)
    assert rig.controller.mode is ExecutionMode.EMERGENCY_STOP
    assert rig.router.submit(intent(), account(), NOW).reason_code == "LIVE_MODE_FORBIDS"


def test_reconciliation_divergences_trip_the_kill_switch(rig: Rig) -> None:
    rig.to_testnet()
    rig.venue.pos[INST] = Decimal("0.3")  # held before the session: the baseline
    assert rig.reconcile(NOW).clean
    rig.venue.orders["foreign"] = OrderStatus(
        "foreign",
        "x9",
        INST,
        OrderState.ACKNOWLEDGED,
        Decimal(1),
        Decimal(0),
        None,
        Decimal(0),
        "",
        NOW,
        "live",
    )
    rep = rig.reconcile(NOW + S)
    assert not rep.clean and any("UNKNOWN_VENUE_ORDER" in d for d in rep.divergences)
    assert rig.kill.blocking([(Scope.ACCOUNT, "acct1")]) is not None
    del rig.venue.orders["foreign"]
    rig.venue.pos[INST] = Decimal("0.5")  # someone traded outside the router
    rep = rig.reconcile(NOW + 2 * S)
    assert any(d.startswith("POSITION") for d in rep.divergences)


def test_clock_skew_is_a_divergence(rig: Rig) -> None:
    rig.to_testnet()
    rep = rig.reconcile(NOW, skew_ns=2 * S)
    assert not rep.clean and rep.divergences == ["CLOCK_SKEW 2000 ms"]
    assert rig.router.submit(intent(), account(), NOW).reason_code == "LIVE_KILL_SWITCH"


def test_local_checks_refuse_before_the_venue(rig: Rig) -> None:
    rig.to_testnet()
    rig.reconcile(NOW)
    cases = {
        "LIVE_INSTRUMENT_RULES": intent(size=Decimal("0.015")),
        "LIVE_INSTRUMENT_NOT_ALLOWED": intent(instrument_id="ETH-USDT-SWAP"),
        "LIVE_RISK_INTENT_MISMATCH": replace(intent(), size=Decimal("0.02")),
        "LIVE_MARKET_ENTRY": replace(intent(), order_type="market", price=None),
        "LIVE_NO_REASON": intent(reason=" "),
    }
    for code, it in cases.items():
        assert rig.router.submit(it, account(), NOW).reason_code == code, code
    off_tick = intent(price=Decimal("60000.05"))
    assert rig.router.submit(off_tick, account(), NOW).reason_code == "LIVE_INSTRUMENT_RULES"
    big = intent(size=Decimal("10"))  # 6,000 USD notional
    assert rig.router.submit(big, account(), NOW).reason_code == "RISK_NOTIONAL_LIMIT"
    assert rig.venue.place_calls == []
    assert len(list(rig.journal.records("LIVE_REFUSAL"))) == len(cases) + 2


def test_cancel_is_confirmed_by_the_venue(rig: Rig) -> None:
    rig.to_testnet()
    rig.reconcile(NOW)
    order = rig.router.submit(intent(), account(), NOW).value
    assert order is not None
    assert rig.router.cancel(order.client_order_id, NOW + S).ok
    assert order.state is OrderState.CANCELED
    assert rig.router.cancel(order.client_order_id, NOW + S).reason_code == "LIVE_CANCEL_NOTHING"


def test_restart_recovers_orders_and_never_reuses_ids(rig: Rig) -> None:
    rig.to_testnet()
    rig.reconcile(NOW)
    rig.router.submit(intent(), account(), NOW)
    stuck: list[str] = []

    def crash(req: OrderRequest) -> None:
        stuck.append(req.client_order_id)
        raise KeyboardInterrupt  # the process dies after the write-ahead record

    rig.venue.on_place = crash
    with pytest.raises(KeyboardInterrupt):
        rig.router.submit(intent(), account(), NOW + 1)
    rig.venue.on_place = None
    rig.journal.close()
    rig.journal = Journal(rig.tmp / "live.jsonl")
    _OPEN.append(rig.journal)
    history = list(rig.journal.records())
    router = rig.make_router(history)
    assert router.orders[stuck[0]].state is OrderState.UNKNOWN_NEEDS_RECONCILIATION
    assert router.baseline == {}
    used = set(router.orders)
    assert router._ids.next() not in used


def test_lost_subscription_refuses_new_exposure_but_not_exits(rig: Rig) -> None:
    rig.to_testnet()
    rig.reconcile(NOW)
    lost = replace(rig.router.auth, subscription_active=False)
    rig.router.update_authorization(lost, NOW)
    assert rig.router.submit(intent(), account(), NOW + 1).reason_code == "LIVE_SUBSCRIPTION_INACTIVE"
    assert rig.router.submit(intent(side=Side.SELL, reduce_only=True), account(), NOW + 2).ok
    assert [r for r in rig.journal.records() if r["kind"] == "LIVE_AUTHORIZATION"]
    with pytest.raises(ValueError, match="another account"):
        rig.router.update_authorization(replace(lost, account_id="acct2"), NOW + 3)
