"""Autonomous kill switch and its watchdogs (spec §6.2, §16, §17.6).

A trip stops **new exposure** at one scope (platform, engine, exchange, strategy, tenant or
account) and puts that scope in reduce-only mode: exits and protective stops keep working.
What happens to positions that are still open is a separate, explicit policy of the protected
limits (``kill_switch_positions``): keep them with their protective stops, or flatten them.

A trip is never cleared automatically. ``reset`` requires a named operator and a reason, and
both are recorded. Watchdogs trip the switch on their own:

- ``HeartbeatWatchdog``: no market data for longer than ``max_data_staleness_ns``;
- ``RejectWindow`` (held by the strategy): ``max_order_rejects`` venue rejections within
  ``reject_window_ns`` stop its entries, and the trading loop trips the strategy scope.

The switch is thread-safe: a watchdog thread may trip it while the trading loop runs. It only
sets state; the trading loop applies it before every decision (``blocking``). Stopping the
process does not close a position on a venue: that is why the policy is explicit.
"""

from __future__ import annotations

import threading
from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass
from enum import StrEnum
from typing import Any


class Scope(StrEnum):
    PLATFORM = "PLATFORM"
    ENGINE = "ENGINE"
    EXCHANGE = "EXCHANGE"
    STRATEGY = "STRATEGY"
    TENANT = "TENANT"
    ACCOUNT = "ACCOUNT"


class PositionPolicy(StrEnum):
    KEEP_PROTECTIVE_STOPS = "KEEP_PROTECTIVE_STOPS"
    FLATTEN = "FLATTEN"


@dataclass(frozen=True, slots=True)
class Trip:
    scope: Scope
    key: str  # e.g. "ENGINE_A_CRYPTO", "MEXC", "trend_ema"; "*" for the platform
    reason: str
    at_ns: int


@dataclass(frozen=True, slots=True)
class Reset:
    scope: Scope
    key: str
    operator: str
    reason: str
    at_ns: int


Listener = Callable[[str, dict[str, Any]], None]  # ("KILL_SWITCH_TRIP" | "..._RESET", body)


class KillSwitch:
    def __init__(self, policy: PositionPolicy, listener: Listener | None = None) -> None:
        self.policy = policy
        self._listeners: list[Listener] = [] if listener is None else [listener]
        self._lock = threading.Lock()
        self._active: dict[tuple[Scope, str], Trip] = {}
        self.history: list[Trip | Reset] = []

    def trip(self, scope: Scope, key: str, reason: str, at_ns: int) -> bool:
        """Trip a scope; returns False when it was already tripped (the first reason is kept)."""
        if not key or not reason:
            raise ValueError("a trip needs a key and a reason")
        with self._lock:
            if (scope, key) in self._active:
                return False
            trip = Trip(scope, key, reason, at_ns)
            self._active[(scope, key)] = trip
            self.history.append(trip)
        self._notify("KILL_SWITCH_TRIP", {**asdict(trip), "policy": self.policy})
        return True

    def reset(self, scope: Scope, key: str, operator: str, reason: str, at_ns: int) -> None:
        """Human decision only: a named operator and a reason are mandatory and recorded."""
        if not operator.strip() or not reason.strip():
            raise ValueError("a reset needs a named operator and a reason")
        with self._lock:
            if (scope, key) not in self._active:
                raise KeyError(f"{scope}:{key} is not tripped")
            del self._active[(scope, key)]
            reset = Reset(scope, key, operator, reason, at_ns)
            self.history.append(reset)
        self._notify("KILL_SWITCH_RESET", asdict(reset))

    def subscribe(self, listener: Listener) -> None:
        """Add a listener: one switch can be shared by every engine session and the supervisor."""
        with self._lock:
            self._listeners.append(listener)

    def _notify(self, kind: str, body: dict[str, Any]) -> None:
        with self._lock:
            listeners = list(self._listeners)
        for listener in listeners:
            listener(kind, dict(body))

    def blocking(self, context: Iterable[tuple[Scope, str]]) -> Trip | None:
        """The first active trip that covers this context (the platform covers everything)."""
        wanted = {(Scope.PLATFORM, "*"), *context}
        with self._lock:
            for key in wanted:
                trip = self._active.get(key)
                if trip is not None:
                    return trip
        return None

    @property
    def active(self) -> list[Trip]:
        with self._lock:
            return sorted(self._active.values(), key=lambda t: (t.at_ns, t.scope, t.key))


class HeartbeatWatchdog:
    """Trips ``scope:key`` when no market data arrived for longer than ``max_silence_ns``."""

    def __init__(self, switch: KillSwitch, scope: Scope, key: str, max_silence_ns: int) -> None:
        if max_silence_ns <= 0:
            raise ValueError("max_silence_ns must be positive")
        self.switch, self.scope, self.key, self.max_silence_ns = switch, scope, key, max_silence_ns
        self._lock = threading.Lock()
        self._last_ns: int | None = None

    def beat(self, at_ns: int) -> None:
        with self._lock:
            self._last_ns = at_ns if self._last_ns is None else max(self._last_ns, at_ns)

    @property
    def last_ns(self) -> int | None:
        with self._lock:
            return self._last_ns

    def check(self, now_ns: int) -> bool:
        """True when this check tripped the switch. Silence before the first beat also counts."""
        last = self.last_ns
        if last is not None and now_ns - last <= self.max_silence_ns:
            return False
        silence = "never" if last is None else f"{(now_ns - last) / 1e9:.1f} s"
        return self.switch.trip(self.scope, self.key, f"HEARTBEAT_LOST: no market data for {silence}", now_ns)


class RejectWindow:
    """Venue rejections within a sliding time window (pure state: replays identically)."""

    def __init__(self, max_rejects: int, window_ns: int) -> None:
        if max_rejects < 1 or window_ns <= 0:
            raise ValueError("max_rejects >= 1 and window_ns > 0 required")
        self.max_rejects, self.window_ns = max_rejects, window_ns
        self._times: deque[int] = deque()

    def record(self, at_ns: int) -> bool:
        """Record one rejection; True once the window holds ``max_rejects`` of them."""
        self._times.append(at_ns)
        while self._times and at_ns - self._times[0] > self.window_ns:
            self._times.popleft()
        return len(self._times) >= self.max_rejects

    def reason(self) -> str:
        return f"REJECT_RATE: {len(self._times)} venue rejections within {self.window_ns / 1e9:.0f} s"


class WatchdogThread(threading.Thread):
    """Checks the heartbeat on its own thread, so a stalled trading loop still trips the switch."""

    def __init__(
        self, watchdog: HeartbeatWatchdog, clock_ns: Callable[[], int], period_s: float = 1.0
    ) -> None:
        super().__init__(name="dualquant-heartbeat-watchdog", daemon=True)
        self.watchdog, self.clock_ns, self.period_s = watchdog, clock_ns, period_s
        self._stop_event = threading.Event()

    def run(self) -> None:
        while not self._stop_event.wait(self.period_s):
            self.watchdog.check(self.clock_ns())

    def stop(self) -> None:
        self._stop_event.set()
