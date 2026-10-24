"""Load protections: rate limits per key and tenant, bounded admission (503), venue circuit breaker."""

from __future__ import annotations

import http.client
import threading
import time
from collections.abc import Callable
from typing import Any

import pytest

from dualquant.live.modes import Environment
from dualquant.live.venue import VenueError, VenueErrorKind
from dualquant.platform.connections import ProbeResult
from dualquant.platform.dashboard import DashboardApp, Request, Response, serve
from dualquant.platform.resilience import (
    PRUNE_EVERY,
    Admission,
    CircuitBreaker,
    RateLimiter,
    breaker_probe,
)
from dualquant.platform.vault import SecretValue


class Tick:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


def test_rate_limiter_window_and_pruning_of_idle_keys() -> None:
    clock = Tick()
    rl = RateLimiter(2, 1.0, clock)
    assert rl.allow("a") and rl.allow("a") and not rl.allow("a") and rl.refused == 1
    clock.t = 1.0
    assert rl.allow("a")  # the window slid
    for i in range(PRUNE_EVERY):
        rl.allow(f"user{i}")
    clock.t = 10.0
    for _ in range(PRUNE_EVERY):
        rl.allow("live")
    assert rl.keys() <= 2  # idle subscribers do not accumulate


def test_admission_bounds_inflight_and_refuses_with_503() -> None:
    gate = Admission(2, 0.05)
    assert gate.enter() and gate.enter() and not gate.enter()
    assert (gate.inflight, gate.peak, gate.refused) == (2, 2, 1)
    gate.leave()
    assert gate.enter()
    with pytest.raises(ValueError, match="max_inflight"):
        Admission(0, 1.0)


class SlowApp(DashboardApp):
    def __init__(self, release: threading.Event) -> None:  # no platform needed for this route
        self.release = release

    def handle(self, req: Request) -> Response:
        self.release.wait(5)
        return Response(200, b"{}")


def test_server_answers_503_with_retry_after_when_full() -> None:
    release = threading.Event()
    server = serve(SlowApp(release), port=0, admission=Admission(1, 0.1))
    port = server.server_address[1]
    results: list[int] = []

    def get() -> None:
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        c.request("GET", "/healthz")
        r = c.getresponse()
        r.read()
        results.append(r.status)
        c.close()

    first = threading.Thread(target=get)
    first.start()
    while server.admission.inflight == 0:
        threading.Event().wait(0.01)
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    c.request("GET", "/healthz")
    r = c.getresponse()
    assert r.status == 503 and r.getheader("Retry-After") == "1" and b"OVERLOADED" in r.read()
    c.close()
    release.set()
    first.join()
    server.shutdown()
    server.server_close()
    assert results == [200] and server.admission.refused == 1


class RefusingApp(DashboardApp):
    def __init__(self) -> None:
        pass

    def handle(self, req: Request) -> Response:
        return Response(429, b'{"error":"RATE_LIMITED"}')


def test_429_is_held_outside_admission_and_closes_when_slots_are_full() -> None:
    server = serve(RefusingApp(), port=0, admission=Admission(1, 0.1), tarpit_s=0.5, tarpit_slots=1)
    port = server.server_address[1]
    held: list[tuple[int, float]] = []

    def get() -> None:
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        t0 = time.monotonic()
        c.request("GET", "/api/me")
        r = c.getresponse()
        r.read()
        held.append((r.status, time.monotonic() - t0))
        c.close()

    first = threading.Thread(target=get)
    first.start()
    threading.Event().wait(0.15)  # the first refusal now holds the only slot, not admission
    assert server.admission.inflight == 0
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    t0 = time.monotonic()
    c.request("GET", "/api/me")
    r = c.getresponse()
    r.read()
    fast = time.monotonic() - t0
    assert r.status == 429 and r.getheader("Connection") == "close" and r.getheader("Retry-After") == "1"
    c.close()
    first.join()
    server.shutdown()
    server.server_close()
    assert fast < 0.4 and held[0][0] == 429 and held[0][1] >= 0.5


def _venue(kind: VenueErrorKind) -> Callable[[], Any]:
    def fail() -> Any:
        raise VenueError(kind, "X", "boom")

    return fail


def test_circuit_breaker_opens_half_opens_and_closes() -> None:
    clock = Tick()
    cb = CircuitBreaker(threshold=3, cooldown_s=10.0, clock=clock)
    for _ in range(3):
        with pytest.raises(VenueError):
            cb.call("OKX:TESTNET", _venue(VenueErrorKind.TRANSIENT))
    assert cb.state("OKX:TESTNET") == "OPEN"
    calls = []
    with pytest.raises(VenueError, match="CIRCUIT_OPEN"):
        cb.call("OKX:TESTNET", lambda: calls.append(1))
    assert calls == [] and cb.state("OKX:PRODUCTION") == "CLOSED"  # other keys unaffected
    clock.t = 10.0
    assert cb.state("OKX:TESTNET") == "HALF_OPEN"
    with pytest.raises(VenueError):  # the trial fails: open again for a full cool-down
        cb.call("OKX:TESTNET", _venue(VenueErrorKind.RATE_LIMITED))
    assert cb.state("OKX:TESTNET") == "OPEN"
    clock.t = 20.0
    assert cb.call("OKX:TESTNET", lambda: 7) == 7 and cb.state("OKX:TESTNET") == "CLOSED"


def test_subscriber_side_errors_do_not_open_the_circuit() -> None:
    cb = CircuitBreaker(threshold=2, cooldown_s=10.0, clock=Tick())
    for kind in (VenueErrorKind.AUTH, VenueErrorKind.REJECTED, VenueErrorKind.AUTH):
        with pytest.raises(VenueError):
            cb.call("OKX:TESTNET", _venue(kind))
    assert cb.state("OKX:TESTNET") == "CLOSED"
    with pytest.raises(KeyError):  # a bug on our side says nothing about the venue
        cb.call("OKX:TESTNET", lambda: {}["x"])
    assert cb.state("OKX:TESTNET") == "CLOSED"


def test_breaker_probe_pauses_a_failing_venue() -> None:
    n = {"calls": 0}

    def probe(exchange: str, environment: Environment, credentials: dict[str, SecretValue]) -> ProbeResult:
        n["calls"] += 1
        raise VenueError(VenueErrorKind.TRANSIENT, "HTTP503", "down")

    guarded = breaker_probe(probe, CircuitBreaker(threshold=2, cooldown_s=60.0, clock=Tick()))
    for _ in range(5):
        with pytest.raises(VenueError):
            guarded("OKX", Environment.TESTNET, {})
    assert n["calls"] == 2  # three validations were answered without calling the venue


def test_allocator_tuning_is_applied_on_glibc() -> None:
    import os

    from dualquant.platform.service import tune_allocator

    try:
        glibc = bool(os.confstr("CS_GNU_LIBC_VERSION"))
    except (ValueError, OSError):
        glibc = False
    if not glibc:
        pytest.skip("not glibc: the allocator is left as it is")
    assert tune_allocator() is True
