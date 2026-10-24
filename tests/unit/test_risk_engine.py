from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from dualquant.common.events import EngineId, Side
from dualquant.common.results import Outcome
from dualquant.config.models import DualQuantConfig
from dualquant.risk.risk_engine import AccountState, OrderIntent, RiskEngine, RiskReason

NOW = 1_000_000_000_000
A = EngineId.ENGINE_A_CRYPTO


@pytest.fixture
def engine(config: DualQuantConfig) -> RiskEngine:
    return RiskEngine(A, config.risk_a)


def order(**kw: object) -> OrderIntent:
    base = OrderIntent(
        A,
        "BTCUSDT-PERP",
        Side.BUY,
        Decimal("0.001"),
        Decimal("60000"),
        Decimal("59900"),
        Decimal("0.0005"),
        reference_price=Decimal("60000"),
    )
    return replace(base, **kw)  # type: ignore[arg-type]


def account(**kw: object) -> AccountState:
    base = AccountState(A, Decimal("20"), Decimal("20"), Decimal("20"), 0, Decimal(0), 0, NOW - 1)
    return replace(base, **kw)  # type: ignore[arg-type]


def test_reasonable_order_accepted(engine: RiskEngine) -> None:
    # notional 6 USD, leverage 0.3, planned loss 0.01 + fees 0.006 <= 1% of 20 USD equity
    res = engine.check(order(quantity=Decimal("0.0001")), account(), NOW)
    assert res.ok, res
    assert res.value is not None and res.value.planned_loss <= Decimal("0.2")


@pytest.mark.parametrize(
    ("o", "a", "reason"),
    [
        ({}, {"engine_id": EngineId.ENGINE_B_GOLD}, RiskReason.ENGINE_MISMATCH),
        ({"engine_id": EngineId.ENGINE_B_GOLD}, {}, RiskReason.ENGINE_MISMATCH),
        ({"quantity": Decimal("NaN")}, {}, RiskReason.INVALID_ORDER),
        ({"quantity": Decimal("0")}, {}, RiskReason.INVALID_ORDER),
        ({"side": Side.NONE}, {}, RiskReason.INVALID_ORDER),
        ({}, {"equity": Decimal("0")}, RiskReason.NON_POSITIVE_EQUITY),
        ({}, {"last_data_available_ns": NOW - 10**12}, RiskReason.STALE_DATA),
        ({}, {"last_data_available_ns": NOW + 1}, RiskReason.STALE_DATA),
        ({}, {"equity": Decimal("19.3")}, RiskReason.DAILY_LOSS),
        ({}, {"peak_equity": Decimal("30"), "start_of_day_equity": Decimal("20")}, RiskReason.DRAWDOWN),
        ({}, {"consecutive_losses": 5}, RiskReason.CONSECUTIVE_LOSSES),
        ({}, {"open_positions": 3}, RiskReason.MAX_POSITIONS),
        ({"stop_price": None}, {}, RiskReason.NO_EXIT_SCENARIO),
        ({"stop_price": Decimal("60100")}, {}, RiskReason.NO_EXIT_SCENARIO),
        ({"quantity": Decimal("0.01")}, {}, RiskReason.NOTIONAL),
        ({"reference_price": None}, {}, RiskReason.NO_REFERENCE_PRICE),
        ({"reference_price": Decimal("NaN")}, {}, RiskReason.NO_REFERENCE_PRICE),
        ({"reference_price": Decimal("60700")}, {}, RiskReason.PRICE_COLLAR),
        ({"reference_price": Decimal("59300")}, {}, RiskReason.PRICE_COLLAR),
        ({"quantity": Decimal("0.0015")}, {"gross_notional": Decimal("20")}, RiskReason.LEVERAGE),
        ({"quantity": Decimal("0.0015")}, {}, RiskReason.POSITION_RISK),
    ],
)
def test_refusals_have_stable_reason(
    engine: RiskEngine, o: dict[str, object], a: dict[str, object], reason: RiskReason
) -> None:
    res = engine.check(order(**o), account(**a), NOW)
    assert res.outcome is Outcome.ORDER_REFUSED
    assert res.reason_code == reason


def test_fail_closed_on_internal_error(engine: RiskEngine) -> None:
    res = engine.check(order(quantity="bad"), account(), NOW)  # type: ignore[arg-type]
    assert res.outcome is Outcome.ORDER_REFUSED and res.reason_code == RiskReason.CHECK_ERROR


def test_halt_refuses_everything_including_new_entries(engine: RiskEngine) -> None:
    engine.halt()
    assert engine.check(order(quantity=Decimal("0.0001")), account(), NOW).reason_code == RiskReason.HALTED


def test_reducing_orders_allowed_after_loss_limits(engine: RiskEngine) -> None:
    res = engine.check(order(reduces_exposure=True, stop_price=None), account(equity=Decimal("15")), NOW)
    assert res.ok
    # an exit never needs a reference price and is never blocked by the collar
    gap = order(reduces_exposure=True, stop_price=None, reference_price=Decimal("50000"))
    assert engine.check(gap, account(), NOW).ok
    assert engine.check(order(reduces_exposure=True, reference_price=None), account(), NOW).ok


def test_price_collar_boundary(engine: RiskEngine) -> None:
    small = Decimal("0.0001")
    inside = order(quantity=small, entry_price=Decimal("60000"), reference_price=Decimal("60600"))
    assert engine.check(inside, account(), NOW).ok  # 0.99 % away
    outside = order(quantity=small, entry_price=Decimal("60000"), reference_price=Decimal("59400"))
    assert engine.check(outside, account(), NOW).reason_code == RiskReason.PRICE_COLLAR  # 1.01 %


def test_limits_cannot_be_mutated(config: DualQuantConfig) -> None:
    with pytest.raises(Exception, match="frozen"):
        config.risk_a.max_daily_loss = Decimal("0.9")  # type: ignore[misc]


@given(
    qty=st.decimals(min_value=Decimal("0.00001"), max_value=Decimal("1"), places=5),
    stop_dist=st.decimals(min_value=Decimal("1"), max_value=Decimal("5000"), places=2),
    equity=st.decimals(min_value=Decimal("1"), max_value=Decimal("1000"), places=2),
)
def test_accepted_orders_always_respect_limits(
    config: DualQuantConfig, qty: Decimal, stop_dist: Decimal, equity: Decimal
) -> None:
    eng = RiskEngine(A, config.risk_a)
    lim = config.risk_a
    res = eng.check(
        order(quantity=qty, stop_price=Decimal("60000") - stop_dist),
        account(equity=equity, start_of_day_equity=equity, peak_equity=equity),
        NOW,
    )
    if res.ok:
        assert res.value is not None
        assert res.value.notional <= lim.max_notional_usd
        assert res.value.leverage_after <= lim.max_leverage
        assert res.value.planned_loss <= lim.max_risk_per_position * equity


def test_breach_requires_flatten(engine: RiskEngine) -> None:
    assert engine.breach(account()) is None
    assert engine.breach(account(equity=Decimal("19.3"))) == RiskReason.DAILY_LOSS
    assert engine.breach(account(peak_equity=Decimal("30"))) == RiskReason.DRAWDOWN
    assert engine.breach(account(equity=Decimal("0"))) == RiskReason.NON_POSITIVE_EQUITY
