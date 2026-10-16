from __future__ import annotations

from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from dualquant.common.events import EngineId, ordered
from tests.conftest import MINUTE_NS, make_event


def test_valid_event_has_stable_id() -> None:
    a, b = make_event(), make_event(ingestion_time=99 * MINUTE_NS)
    assert a.event_id == b.event_id  # ingestion time does not change identity
    assert a.event_id != make_event(price=Decimal("60000.6")).event_id


@pytest.mark.parametrize(
    "overrides",
    [
        {"received_time": 9 * MINUTE_NS},
        {"available_time": 10 * MINUTE_NS + 1},
        {"ingestion_time": 10 * MINUTE_NS},
        {"price": Decimal("NaN")},
        {"price": Decimal("-1")},
        {"price": Decimal("0")},
        {"quantity": Decimal("Infinity")},
        {"unknown_field": 1},
        {"event_time": -1},
        {"engine_id": "ENGINE_C"},
    ],
)
def test_impossible_events_rejected(overrides: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        make_event(**overrides)


def test_events_are_immutable() -> None:
    event = make_event()
    with pytest.raises(ValidationError):
        event.price = Decimal(1)  # type: ignore[misc]


def test_duplicates_rejected() -> None:
    with pytest.raises(ValueError, match="duplicate"):
        ordered([make_event(), make_event()])


@given(st.permutations(list(range(8))))
def test_ordering_is_total_and_input_order_independent(perm: list[int]) -> None:
    events = [
        make_event(
            sequence=i % 3,
            event_time=(i // 2) * MINUTE_NS,
            received_time=(i // 2 + 1) * MINUTE_NS,
            available_time=(i // 2 + 1) * MINUTE_NS,
            ingestion_time=(i // 2 + 1) * MINUTE_NS,
            price=Decimal(100 + i),
            engine_id=EngineId.ENGINE_B_GOLD,
        )
        for i in range(8)
    ]
    shuffled = [events[i] for i in perm]
    assert [e.event_id for e in ordered(shuffled)] == [e.event_id for e in ordered(events)]
    keys = [e.sort_key() for e in ordered(events)]
    assert keys == sorted(keys)
