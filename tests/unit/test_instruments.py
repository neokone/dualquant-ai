from __future__ import annotations

from decimal import Decimal

import pytest
from pydantic import ValidationError

from dualquant.common.errors import ConfigurationError
from dualquant.common.events import EngineId
from dualquant.instruments.nautilus_factory import build_instrument, to_venue_quantity
from dualquant.instruments.specs import InstrumentKind, Provenance
from tests.engines_helpers import spec

A, B = EngineId.ENGINE_A_CRYPTO, EngineId.ENGINE_B_GOLD


def test_repository_specs_load_and_flag_assumptions() -> None:
    for engine in (A, B):
        s = spec(engine)
        assert s.engine_id is engine
        assert s.assumptions(), "unverified specs must be reported as assumptions"


def test_gold_conversions_lot_tick_pnl() -> None:
    s = spec(B)
    assert s.tick_value() == Decimal("1.00")  # 0.01 USD x 100 oz per lot
    assert s.round_quantity(Decimal("0.019")) == Decimal("0.01")  # rounds down, never up
    assert s.round_price(Decimal("2000.005")) == Decimal("2000.00")  # half-even on ties
    assert s.pnl(Decimal("2000"), Decimal("2001.5"), Decimal("0.10"), long=True) == Decimal("15.0")
    assert s.pnl(Decimal("2000"), Decimal("2001.5"), Decimal("0.10"), long=False) == Decimal("-15.0")
    assert to_venue_quantity(s, Decimal("0.25")) == Decimal("25.00")  # ounces at the venue


def test_crypto_contract_value() -> None:
    s = spec(A)
    assert s.pnl(Decimal("60000"), Decimal("60100"), Decimal("10"), long=True) == Decimal("0.1000")
    inst = build_instrument(s)
    assert str(inst.id) == "BTC_USDT.MEXC" and inst.multiplier.as_decimal() == Decimal("0.0001")


def test_gold_instrument_quantity_in_ounces() -> None:
    inst = build_instrument(spec(B))
    assert inst.size_increment.as_decimal() == Decimal("1") and inst.min_quantity.as_decimal() == Decimal("1")


def test_unknown_field_blocks_build() -> None:
    s = spec(B)
    data = s.model_dump()
    data["taker_fee"] = None
    data["provenance"] = {**s.provenance, "taker_fee": Provenance.UNKNOWN}
    unknown = type(s).model_validate(data)
    with pytest.raises(ConfigurationError, match="UNKNOWN"):
        build_instrument(unknown)


@pytest.mark.parametrize(
    "change",
    [
        {"taker_fee": None},  # None without UNKNOWN mark
        {"provenance": {}},  # provenance must cover all tracked fields
        {"kind": InstrumentKind.CRYPTO_PERPETUAL},  # gold engine cannot hold a crypto instrument
        {"min_quantity": Decimal("0.015")},  # not a multiple of the step
        {"margin_maint": Decimal("0.5")},  # maintenance above initial
        {"tick_size": Decimal("-0.01")},
    ],
)
def test_inconsistent_specs_rejected(change: dict[str, object]) -> None:
    data = spec(B).model_dump()
    data.update(change)
    with pytest.raises(ValidationError):
        type(spec(B)).model_validate(data)
