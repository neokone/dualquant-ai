"""Load protections of the platform (spec §17.8): rate limits, admission control, circuit breaker.

- :class:`RateLimiter`: sliding window per key (session, tenant, client IP); idle keys are pruned so
  thousands of subscribers do not grow memory without bound.
- :class:`Admission`: a bounded number of requests in flight; a request that cannot enter within a
  short wait is refused with 503 and ``Retry-After`` (backpressure) instead of piling up threads.
- :class:`CircuitBreaker`: after repeated venue-side failures (unavailable, rate limited, lost
  response) calls to that venue stop for a cool-down, so one venue outage does not burn every
  subscriber's API budget. Failures caused by the subscriber's key (authentication, rejection) do
  not count.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field

from dualquant.live.modes import Environment
from dualquant.live.venue import VenueError, VenueErrorKind
from dualquant.platform.connections import Probe, ProbeResult
from dualquant.platform.vault import SecretValue

PRUNE_EVERY = 4096


class RateLimiter:
    """Sliding window per key: at most ``limit`` events per ``window_s``."""

    def __init__(self, limit: int, window_s: float, clock: Callable[[], float] = time.monotonic) -> None:
        self.limit, self.window, self._clock = limit, window_s, clock
        self._events: dict[str, deque[float]] = {}
        self._lock = threading.Lock()
        self._calls = 0
        self.refused = 0

    def allow(self, key: str) -> bool:
        now = self._clock()
        with self._lock:
            self._calls += 1
            if self._calls % PRUNE_EVERY == 0:
                self._prune(now)
            q = self._events.setdefault(key, deque())
            while q and now - q[0] >= self.window:
                q.popleft()
            if len(q) >= self.limit:
                self.refused += 1
                return False
            q.append(now)
            return True

    def _prune(self, now: float) -> None:
        for k in [k for k, q in self._events.items() if not q or now - q[-1] >= self.window]:
            del self._events[k]

    def keys(self) -> int:
        with self._lock:
            return len(self._events)


class Admission:
    """At most ``max_inflight`` requests at once; others wait up to ``wait_s``, then are refused."""

    def __init__(self, max_inflight: int, wait_s: float) -> None:
        if max_inflight < 1 or wait_s < 0:
            raise ValueError("max_inflight >= 1 and wait_s >= 0")
        self.max_inflight, self.wait_s = max_inflight, wait_s
        self._sem = threading.BoundedSemaphore(max_inflight)
        self._lock = threading.Lock()
        self.inflight = self.peak = self.admitted = self.refused = 0

    def enter(self) -> bool:
        if not self._sem.acquire(timeout=self.wait_s):
            with self._lock:
                self.refused += 1
            return False
        with self._lock:
            self.inflight += 1
            self.admitted += 1
            self.peak = max(self.peak, self.inflight)
        return True

    def leave(self) -> None:
        with self._lock:
            self.inflight -= 1
        self._sem.release()


COUNTED = frozenset({VenueErrorKind.TRANSIENT, VenueErrorKind.RATE_LIMITED, VenueErrorKind.UNKNOWN_OUTCOME})


@dataclass
class _State:
    failures: int = 0
    open_until: float = 0.0
    trial: bool = False  # a half-open trial call is in progress


@dataclass
class CircuitBreaker:
    """Per key (venue and environment): ``threshold`` consecutive failures open it for ``cooldown_s``.

    After the cool-down one trial call goes through (half-open); success closes the circuit, a new
    failure opens it again. While open, calls fail at once with ``VENUE_TRANSIENT:CIRCUIT_OPEN``.
    """

    threshold: int = 5
    cooldown_s: float = 30.0
    clock: Callable[[], float] = time.monotonic
    _states: dict[str, _State] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def state(self, key: str) -> str:
        with self._lock:
            s = self._states.get(key)
            if s is None or s.open_until == 0.0:
                return "CLOSED"
            return "OPEN" if self.clock() < s.open_until else "HALF_OPEN"

    def _admit(self, key: str) -> None:
        with self._lock:
            s = self._states.setdefault(key, _State())
            if s.open_until == 0.0:
                return
            if self.clock() < s.open_until or s.trial:
                raise VenueError(
                    VenueErrorKind.TRANSIENT, "CIRCUIT_OPEN", f"{key}: venue paused after errors"
                )
            s.trial = True

    def _record(self, key: str, *, failed: bool | None) -> None:
        """``failed`` None: the call broke on our side, which says nothing about the venue."""
        with self._lock:
            s = self._states.setdefault(key, _State())
            s.trial = False
            if failed is None:
                return
            if not failed:
                s.failures, s.open_until = 0, 0.0
                return
            s.failures += 1
            if s.failures >= self.threshold or s.open_until != 0.0:
                s.open_until = self.clock() + self.cooldown_s

    def call[T](self, key: str, fn: Callable[[], T]) -> T:
        self._admit(key)
        try:
            out = fn()
        except VenueError as exc:
            self._record(key, failed=exc.kind in COUNTED)
            raise
        except BaseException:
            self._record(key, failed=None)
            raise
        self._record(key, failed=False)
        return out


def breaker_probe(probe: Probe, breaker: CircuitBreaker) -> Probe:
    """Wrap a connection probe so a failing venue is paused instead of retried by every validation."""

    def guarded(exchange: str, environment: Environment, credentials: dict[str, SecretValue]) -> ProbeResult:
        return breaker.call(
            f"{exchange}:{environment.value}", lambda: probe(exchange, environment, credentials)
        )

    return guarded
