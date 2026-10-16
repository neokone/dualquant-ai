"""Controlled clocks and the causal guard (spec rule 2, §9.2, §16)."""

from __future__ import annotations

from dualquant.common.errors import CausalityViolation
from dualquant.common.events import MarketEvent


class SimulationClock:
    """Monotonic simulated clock in UTC nanoseconds. Going backwards is a hard error."""

    def __init__(self, start_ns: int) -> None:
        if start_ns < 0:
            raise ValueError("start_ns must be non-negative")
        self._now = start_ns

    @property
    def now_ns(self) -> int:
        return self._now

    def advance_to(self, ts_ns: int) -> None:
        if ts_ns < self._now:
            raise CausalityViolation(
                "CLOCK_REWIND", f"clock cannot move backwards from {self._now} to {ts_ns}"
            )
        self._now = ts_ns


class CausalGuard:
    """Releases events to decision logic only once they are available at the clock time."""

    def __init__(self, clock: SimulationClock) -> None:
        self._clock = clock

    def assert_usable(self, event: MarketEvent) -> None:
        if event.available_time > self._clock.now_ns:
            raise CausalityViolation(
                "LOOKAHEAD",
                f"event {event.event_id} available at {event.available_time} used at {self._clock.now_ns}",
            )

    def usable(self, events: list[MarketEvent]) -> list[MarketEvent]:
        now = self._clock.now_ns
        return [e for e in events if e.available_time <= now]
