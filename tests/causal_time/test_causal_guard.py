from __future__ import annotations

import pytest

from dualquant.common.clocks import CausalGuard, SimulationClock
from dualquant.common.errors import CausalityViolation
from tests.conftest import MINUTE_NS, make_event


def test_clock_cannot_rewind() -> None:
    clock = SimulationClock(5)
    clock.advance_to(10)
    with pytest.raises(CausalityViolation) as err:
        clock.advance_to(9)
    assert err.value.code == "CLOCK_REWIND" and not err.value.recoverable


def test_event_not_usable_before_available_time() -> None:
    """Negative leakage test: a bar closed at t is not usable at t if it arrives later."""
    event = make_event(
        event_time=10 * MINUTE_NS,
        received_time=11 * MINUTE_NS,
        available_time=11 * MINUTE_NS,
        ingestion_time=11 * MINUTE_NS,
    )
    clock = SimulationClock(10 * MINUTE_NS)
    guard = CausalGuard(clock)
    with pytest.raises(CausalityViolation) as err:
        guard.assert_usable(event)
    assert err.value.code == "LOOKAHEAD"
    assert guard.usable([event]) == []
    clock.advance_to(11 * MINUTE_NS)
    guard.assert_usable(event)
    assert guard.usable([event]) == [event]
