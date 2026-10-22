from __future__ import annotations

import threading
import time

import pytest

from dualquant.risk.kill_switch import (
    HeartbeatWatchdog,
    KillSwitch,
    PositionPolicy,
    RejectWindow,
    Scope,
    WatchdogThread,
)

S = 1_000_000_000
CTX = ((Scope.ENGINE, "ENGINE_A_CRYPTO"), (Scope.EXCHANGE, "MEXC"), (Scope.STRATEGY, "trend_ema"))


def test_trip_blocks_its_scope_and_the_platform_blocks_everything() -> None:
    events: list[tuple[str, dict[str, object]]] = []
    ks = KillSwitch(PositionPolicy.KEEP_PROTECTIVE_STOPS, listener=lambda k, b: events.append((k, b)))
    assert ks.blocking(CTX) is None
    assert ks.trip(Scope.STRATEGY, "other", "test", 1)
    assert ks.blocking(CTX) is None  # another strategy's trip does not leak
    assert ks.trip(Scope.EXCHANGE, "MEXC", "venue down", 2)
    trip = ks.blocking(CTX)
    assert trip is not None and trip.reason == "venue down"
    assert not ks.trip(Scope.EXCHANGE, "MEXC", "again", 3)  # first reason kept, no new event
    ks.trip(Scope.PLATFORM, "*", "operator stop", 4)
    assert ks.blocking([(Scope.ENGINE, "ENGINE_B_GOLD")]) is not None
    assert [k for k, _ in events] == ["KILL_SWITCH_TRIP"] * 3
    assert events[1][1]["policy"] is PositionPolicy.KEEP_PROTECTIVE_STOPS


def test_reset_is_a_named_human_decision() -> None:
    ks = KillSwitch(PositionPolicy.FLATTEN)
    ks.trip(Scope.ENGINE, "ENGINE_A_CRYPTO", "HEARTBEAT_LOST", 1)
    for operator, reason in (("", "ok"), ("roi", " "), ("  ", "")):
        with pytest.raises(ValueError, match="operator"):
            ks.reset(Scope.ENGINE, "ENGINE_A_CRYPTO", operator, reason, 2)
    with pytest.raises(KeyError):
        ks.reset(Scope.STRATEGY, "x", "roi", "nothing to reset", 2)
    ks.reset(Scope.ENGINE, "ENGINE_A_CRYPTO", "roi", "feed restored and checked", 3)
    assert ks.blocking(CTX) is None and ks.active == []
    assert [type(h).__name__ for h in ks.history] == ["Trip", "Reset"]
    with pytest.raises(ValueError):
        ks.trip(Scope.ENGINE, "", "no key", 4)


def test_concurrent_trips_record_exactly_one() -> None:
    ks = KillSwitch(PositionPolicy.KEEP_PROTECTIVE_STOPS)
    results: list[bool] = []
    threads = [
        threading.Thread(target=lambda: results.append(ks.trip(Scope.ENGINE, "A", "race", 1)))
        for _ in range(16)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results.count(True) == 1 and len(ks.history) == 1


def test_heartbeat_watchdog() -> None:
    ks = KillSwitch(PositionPolicy.KEEP_PROTECTIVE_STOPS)
    dog = HeartbeatWatchdog(ks, Scope.ENGINE, "A", 600 * S)
    assert dog.check(0)  # never beat: silence from the start trips
    ks.reset(Scope.ENGINE, "A", "roi", "test", 0)
    dog.beat(10 * S)
    dog.beat(5 * S)  # out of order beats never move the heartbeat back
    assert dog.last_ns == 10 * S
    assert not dog.check(610 * S)
    assert dog.check(611 * S)
    trip = ks.blocking([(Scope.ENGINE, "A")])
    assert trip is not None and trip.reason.startswith("HEARTBEAT_LOST")
    with pytest.raises(ValueError):
        HeartbeatWatchdog(ks, Scope.ENGINE, "A", 0)


def test_reject_window_slides() -> None:
    w = RejectWindow(3, 60 * S)
    assert not w.record(0) and not w.record(30 * S)
    assert not w.record(61 * S)  # the first rejection left the window
    assert w.record(80 * S)
    assert "3 venue rejections" in w.reason()
    with pytest.raises(ValueError):
        RejectWindow(0, 1)


def test_watchdog_thread_trips_a_stalled_loop() -> None:
    ks = KillSwitch(PositionPolicy.KEEP_PROTECTIVE_STOPS)
    dog = HeartbeatWatchdog(ks, Scope.ENGINE, "A", 1 * S)
    dog.beat(0)
    now = [0]
    thread = WatchdogThread(dog, lambda: now[0], period_s=0.01)
    thread.start()
    try:
        time.sleep(0.05)
        assert ks.blocking([(Scope.ENGINE, "A")]) is None
        now[0] = 2 * S  # the trading loop stopped beating
        deadline = time.monotonic() + 2
        while ks.blocking([(Scope.ENGINE, "A")]) is None and time.monotonic() < deadline:
            time.sleep(0.01)
        assert ks.blocking([(Scope.ENGINE, "A")]) is not None
    finally:
        thread.stop()
        thread.join(timeout=1)
    assert not thread.is_alive()
