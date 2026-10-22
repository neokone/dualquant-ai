"""Kill switch, price collar and audit trail in paper sessions (replayed real feed, no network)."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pandas as pd

from dualquant.common.errors import DataError
from dualquant.config.models import DualQuantConfig
from dualquant.paper.feed import ReplaySource
from dualquant.paper.report import summarize, to_markdown
from dualquant.paper.session import PaperSession
from dualquant.risk.kill_switch import KillSwitch, PositionPolicy, Scope
from dualquant.risk.portfolio import EngineSnapshot, PortfolioSupervisor
from tests.integration import test_paper
from tests.integration.test_paper import (
    SPEC,
    STEP,
    WARMUP,
    Clock,
    _bodies,
    _close,
    _config,
    _drive,
)

market = test_paper.market  # shared module fixture: one real-data slice for both files


def _session(path: Path, source: ReplaySource, clock: Clock, limits, **kw: object) -> PaperSession:  # type: ignore[no-untyped-def]
    return PaperSession(_config(**kw), source, SPEC, limits, path, clock=clock)


class DeadSource(ReplaySource):
    """Every read fails: the venue is unreachable."""

    def _call(self) -> None:
        raise DataError("MEXC_UNREACHABLE", "injected outage")


class ShiftedBook(ReplaySource):
    """The live book trades ``shift`` (fraction) away from the last bar close."""

    shift = 0.0

    def book(self, now: pd.Timestamp) -> tuple[float, float, int]:
        bid, ask, ms = super().book(now)
        return bid * (1 + self.shift), ask * (1 + self.shift), ms


def test_heartbeat_loss_trips_survives_restart_and_needs_a_named_reset(
    tmp_path: Path, market: tuple[pd.DataFrame, pd.DataFrame], config: DualQuantConfig
) -> None:
    bars, funding = market
    path = tmp_path / "j.jsonl"
    clock = Clock(_close(bars, WARMUP - 1) + pd.Timedelta(seconds=6))
    session = _session(path, ReplaySource(bars, STEP, funding), clock, config.risk_a)
    _drive(session, clock, bars, WARMUP + 5)
    # the venue goes silent: cycles keep failing for longer than the protected timeout (600 s)
    session.source = DeadSource(bars, STEP, funding)
    for minutes in (1, 5, 9):
        clock.at = _close(bars, WARMUP + 4) + pd.Timedelta(minutes=minutes)
        assert session.cycle() == 0
    assert session.kill_switch.active == []  # 9 minutes of silence: below the timeout
    clock.at = _close(bars, WARMUP + 4) + pd.Timedelta(minutes=11)
    session.cycle()
    trips = list(_bodies_open(session, "KILL_SWITCH_TRIP"))
    assert len(trips) == 1 and trips[0]["reason"].startswith("HEARTBEAT_LOST")
    assert trips[0]["scope"] == "ENGINE" and trips[0]["policy"] == "KEEP_PROTECTIVE_STOPS"
    # the venue is back: bars flow again, but no new entry until a human resets the switch
    session.source = ReplaySource(bars, STEP, funding)
    _drive(session, clock, bars, WARMUP + 40, start=WARMUP + 5)
    blocked = [b["blocked"] for b in _bodies_open(session, "BARS")][5:]
    assert blocked and set(blocked) == {"KILL_SWITCH"}
    session.close()
    # a restart replays the journal: the trip is still active and states still match
    clock.at = _close(bars, WARMUP + 40) + pd.Timedelta(seconds=6)
    session = _session(path, ReplaySource(bars, STEP, funding), clock, config.risk_a)
    assert [t.reason[:14] for t in session.kill_switch.active] == ["HEARTBEAT_LOST"]
    resumed = list(_bodies_open(session, "SESSION_RESUMED"))[-1]
    assert resumed["states_verified"] > 40 and len(resumed["kill_switch_active"]) == 1
    session.reset_kill_switch(Scope.ENGINE, "ENGINE_A_CRYPTO", "roi", "feed restored and checked")
    resets = list(_bodies_open(session, "KILL_SWITCH_RESET"))
    assert resets[0]["operator"] == "roi" and resets[0]["reason"] == "feed restored and checked"
    _drive(session, clock, bars, WARMUP + 60, start=WARMUP + 40)
    assert [b["blocked"] for b in _bodies_open(session, "BARS")][-20:] == [None] * 20
    session.close()
    # the reset is replayed too
    session = _session(path, ReplaySource(bars, STEP, funding), clock, config.risk_a)
    assert session.kill_switch.active == []
    session.close()
    # the summary carries the trip, the named reset and the decision latency
    summary = summarize(path)
    assert [t["reason"][:14] for t in summary.kill_switch_trips] == ["HEARTBEAT_LOST"]
    assert summary.kill_switch_resets[0]["operator"] == "roi"
    assert summary.blocked.get("KILL_SWITCH", 0) >= 30 and summary.decision_latency_ms["n"] > 40
    assert "1 remise(s) à zéro ; ENGINE:ENGINE_A_CRYPTO par roi" in to_markdown(summary)


def test_flatten_policy_closes_open_positions_once_and_blocks_reentry(
    tmp_path: Path, market: tuple[pd.DataFrame, pd.DataFrame], config: DualQuantConfig
) -> None:
    bars, funding = market
    limits = config.risk_a.model_copy(update={"kill_switch_positions": "FLATTEN"})
    clock = Clock(_close(bars, WARMUP - 1) + pd.Timedelta(seconds=6))
    session = _session(
        tmp_path / "j.jsonl", ReplaySource(bars, STEP, funding), clock, limits, strategy="buy_and_hold"
    )
    _drive(session, clock, bars, WARMUP + 3)
    state = list(_bodies_open(session, "STATE"))[-1]
    assert state["net_position"] != "0"  # long from the first live bar
    session.kill_switch.trip(Scope.PLATFORM, "*", "operator stop", int(clock.at.value))
    _drive(session, clock, bars, WARMUP + 10, start=WARMUP + 3)
    state = list(_bodies_open(session, "STATE"))[-1]
    assert state["net_position"] == "0"
    assert state["decisions"].get("FLATTEN:KILL_SWITCH") == 1
    assert state["decisions"].get("BLOCKED:KILL_SWITCH", 0) >= 5  # buy_and_hold keeps asking
    report = session.finish()
    assert report.ledger_gap in {"0", "0E-8"} or abs(float(report.ledger_gap)) < 1e-6


def test_price_collar_blocks_entries_when_the_book_moved_away(
    tmp_path: Path, market: tuple[pd.DataFrame, pd.DataFrame], config: DualQuantConfig
) -> None:
    bars, funding = market
    source = ShiftedBook(bars, STEP, funding)
    clock = Clock(_close(bars, WARMUP - 1) + pd.Timedelta(seconds=6))
    session = _session(tmp_path / "j.jsonl", source, clock, config.risk_a, strategy="buy_and_hold")
    source.shift = 0.02  # the book is 2 % above the close used for sizing (collar: 1 %)
    _drive(session, clock, bars, WARMUP + 3)
    state = list(_bodies_open(session, "STATE"))[-1]
    assert state["decisions"].get("BLOCKED:PRICE_COLLAR") == 3 and "ENTRY" not in state["decisions"]
    source.shift = 0.005  # within the collar
    _drive(session, clock, bars, WARMUP + 4, start=WARMUP + 3)
    state = list(_bodies_open(session, "STATE"))[-1]
    assert state["decisions"].get("ENTRY") == 1
    # audit trio on every decision: data received, decided, simulated order after the latency
    audit = state["audit"]
    received, decided, order = (
        pd.Timestamp(audit[k]) for k in ("data_received_at", "decided_at", "simulated_order_at")
    )
    assert received <= decided < order and order - decided == pd.Timedelta(milliseconds=100)
    bars_rec = list(_bodies_open(session, "BARS"))[-1]
    assert bars_rec["book_mid"] is not None and bars_rec["data_received_at"] == audit["data_received_at"]
    session.close()


def _bodies_open(session: PaperSession, kind: str) -> list[dict]:  # type: ignore[type-arg]
    return [r["body"] for r in session.journal.records(kind)]


def test_bodies_helper_reads_closed_journals(
    tmp_path: Path, market: tuple[pd.DataFrame, pd.DataFrame], config: DualQuantConfig
) -> None:
    bars, funding = market
    clock = Clock(_close(bars, WARMUP - 1) + pd.Timedelta(seconds=6))
    session = _session(tmp_path / "j.jsonl", ReplaySource(bars, STEP, funding), clock, config.risk_a)
    session.close()
    assert next(_bodies(tmp_path / "j.jsonl", "SESSION_START"))["simulated"] is True


def test_a_trip_cancels_working_entries_and_keeps_protective_stops(
    tmp_path: Path, market: tuple[pd.DataFrame, pd.DataFrame], config: DualQuantConfig
) -> None:
    bars, funding = market
    path = tmp_path / "j.jsonl"
    clock = Clock(_close(bars, WARMUP - 1) + pd.Timedelta(seconds=6))
    session = _session(path, ReplaySource(bars, STEP, funding), clock, config.risk_a, strategy="buy_and_hold")
    _drive(session, clock, bars, WARMUP + 1)
    state = list(_bodies_open(session, "STATE"))[-1]
    assert state["decisions"].get("ENTRY") == 1 and state["net_position"] == "0"  # decided, in flight
    session.kill_switch.trip(Scope.EXCHANGE, "MEXC", "venue incident", int(clock.at.value))
    _drive(session, clock, bars, WARMUP + 6, start=WARMUP + 1)
    state = list(_bodies_open(session, "STATE"))[-1]
    # the market entry left before the trip: the cancel is requested, the venue fill wins the race,
    # and the position keeps its reduce-only protective stop; nothing new is entered
    assert state["decisions"].get("CANCEL_REQUESTED:KILL_SWITCH") == 1, state["decisions"]
    assert state["decisions"].get("ENTRY") == 1 and state["net_position"] != "0"
    strategy = session.engine.strategy
    working = strategy.cache.orders_open(instrument_id=strategy.config.instrument_id)
    assert len(working) == 1 and working[0].is_reduce_only
    assert strategy.cancel_open_entries("KILL_SWITCH") == 0  # stops are never cancelled
    assert [b["cancel_entries"] for b in _bodies_open(session, "BARS")].count("KILL_SWITCH") == 1
    session.close()
    # the cancel request is journaled with its bar: a restart replays it and every state matches
    session = _session(path, ReplaySource(bars, STEP, funding), clock, config.risk_a, strategy="buy_and_hold")
    assert list(_bodies_open(session, "SESSION_RESUMED"))[-1]["states_verified"] >= 6
    session.close()


def test_portfolio_supervisor_stops_entries_on_every_engine_sharing_the_switch(
    tmp_path: Path, market: tuple[pd.DataFrame, pd.DataFrame], config: DualQuantConfig
) -> None:
    bars, funding = market
    switch = KillSwitch(PositionPolicy.KEEP_PROTECTIVE_STOPS)
    sup = PortfolioSupervisor(config.risk_platform, switch, ("ENGINE_A_CRYPTO", "ENGINE_B_GOLD"))
    clock = Clock(_close(bars, WARMUP - 1) + pd.Timedelta(seconds=6))
    session = PaperSession(
        _config(),
        ReplaySource(bars, STEP, funding),
        SPEC,
        config.risk_a,
        tmp_path / "j.jsonl",
        clock=clock,
        kill_switch=switch,
        supervisor=sup,
    )
    _drive(session, clock, bars, WARMUP + 3)
    view = sup.view()
    assert view is not None and view.start_of_day_equity == Decimal("20") and switch.active == []
    # the other engine reports a large loss: the platform trips, this engine stops entering
    sup.update(EngineSnapshot("ENGINE_B_GOLD", Decimal("20"), Decimal("23"), Decimal(0), int(clock.at.value)))
    _drive(session, clock, bars, WARMUP + 8, start=WARMUP + 3)
    trips = list(_bodies_open(session, "KILL_SWITCH_TRIP"))
    assert trips[0]["scope"] == "PLATFORM" and "daily loss" in trips[0]["reason"]
    # engine B then went silent: its own scope trips too, and this journal records it
    assert [(t["scope"], t["key"]) for t in trips[1:]] == [("ENGINE", "ENGINE_B_GOLD")]
    assert {b["blocked"] for b in _bodies_open(session, "BARS")[-4:]} == {"KILL_SWITCH"}
    session.close()
