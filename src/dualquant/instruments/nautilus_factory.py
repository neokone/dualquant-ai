"""Build Nautilus Trader instruments from DualQuant specs (spec §4.2, §5.1).

Quantity units on the Nautilus side:
- crypto perpetual: contracts, with ``multiplier = contract_size`` (notional = qty * price * size);
- gold CFD: Nautilus ``Cfd`` has no multiplier, so the venue quantity is expressed in the
  underlying unit (troy ounces) and ``to_venue_quantity`` converts lots to ounces.
"""

from __future__ import annotations

from decimal import Decimal

from nautilus_trader.model.currencies import Currency
from nautilus_trader.model.enums import AssetClass
from nautilus_trader.model.identifiers import InstrumentId, Symbol
from nautilus_trader.model.instruments import Cfd, CryptoPerpetual, Instrument
from nautilus_trader.model.objects import Price, Quantity

from dualquant.common.errors import ConfigurationError
from dualquant.instruments.specs import InstrumentKind, InstrumentSpec

REQUIRED = (
    "tick_size",
    "contract_size",
    "quantity_step",
    "min_quantity",
    "max_quantity",
    "maker_fee",
    "taker_fee",
    "margin_init",
    "margin_maint",
)


def _precision(step: Decimal) -> int:
    exponent = step.normalize().as_tuple().exponent
    assert isinstance(exponent, int)
    return max(0, -exponent)


def _qty(value: Decimal, precision: int) -> Quantity:
    return Quantity(float(value), precision)


def venue_quantity_factor(spec: InstrumentSpec) -> Decimal:
    """Venue quantity per spec quantity unit."""
    if spec.kind is InstrumentKind.GOLD_CFD:
        assert spec.contract_size is not None
        return spec.contract_size
    return Decimal(1)


def to_venue_quantity(spec: InstrumentSpec, quantity: Decimal) -> Decimal:
    return spec.round_quantity(quantity) * venue_quantity_factor(spec)


def build_instrument(spec: InstrumentSpec) -> Instrument:
    spec.require(*REQUIRED)
    assert spec.tick_size and spec.contract_size and spec.quantity_step
    assert spec.min_quantity and spec.max_quantity
    price_precision = _precision(spec.tick_size)
    factor = venue_quantity_factor(spec)
    step = spec.quantity_step * factor
    size_precision = _precision(step)
    common = {
        "instrument_id": InstrumentId.from_str(spec.instrument_id),
        "raw_symbol": Symbol(spec.symbol),
        "quote_currency": Currency.from_str(spec.quote_currency),
        "price_precision": price_precision,
        "price_increment": Price(float(spec.tick_size), price_precision),
        "size_precision": size_precision,
        "size_increment": _qty(step, size_precision),
        "min_quantity": _qty(spec.min_quantity * factor, size_precision),
        "max_quantity": _qty(spec.max_quantity * factor, size_precision),
        "margin_init": spec.margin_init,
        "margin_maint": spec.margin_maint,
        "maker_fee": spec.maker_fee,
        "taker_fee": spec.taker_fee,
        "ts_event": 0,
        "ts_init": 0,
        "info": {"dualquant_spec_version": spec.spec_version, "source": spec.source},
    }
    if spec.kind is InstrumentKind.CRYPTO_PERPETUAL:
        if spec.base_currency is None:
            raise ConfigurationError("SPEC_UNKNOWN_FIELD", f"{spec.instrument_id}: base_currency required")
        return CryptoPerpetual(
            base_currency=Currency.from_str(spec.base_currency),
            settlement_currency=Currency.from_str(spec.settlement_currency),
            is_inverse=False,
            multiplier=_qty(spec.contract_size, _precision(spec.contract_size)),
            **common,
        )
    if spec.kind is InstrumentKind.GOLD_CFD:
        return Cfd(asset_class=AssetClass.COMMODITY, **common)
    raise ConfigurationError("SPEC_KIND_UNSUPPORTED", f"{spec.kind} has no Nautilus mapping yet")
