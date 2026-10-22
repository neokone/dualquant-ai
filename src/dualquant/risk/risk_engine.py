"""Independent, fail-closed pre-trade risk control (spec §6.2, §15).

The engine is constructed with frozen limits and pins their fingerprint: a strategy or an
adaptive component holding a reference cannot relax them. Any internal error refuses the order.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

from dualquant.common.events import EngineId, Side
from dualquant.common.results import Outcome, Result
from dualquant.config.models import RiskLimits


class RiskReason(StrEnum):
    ENGINE_MISMATCH = "RISK_ENGINE_MISMATCH"
    LIMITS_TAMPERED = "RISK_LIMITS_TAMPERED"
    INVALID_ORDER = "RISK_INVALID_ORDER"
    NO_EXIT_SCENARIO = "RISK_NO_EXIT_SCENARIO"
    NON_POSITIVE_EQUITY = "RISK_NON_POSITIVE_EQUITY"
    STALE_DATA = "RISK_STALE_DATA"
    DAILY_LOSS = "RISK_DAILY_LOSS_LIMIT"
    DRAWDOWN = "RISK_DRAWDOWN_LIMIT"
    CONSECUTIVE_LOSSES = "RISK_CONSECUTIVE_LOSSES"
    MAX_POSITIONS = "RISK_MAX_POSITIONS"
    NOTIONAL = "RISK_NOTIONAL_LIMIT"
    LEVERAGE = "RISK_LEVERAGE_LIMIT"
    POSITION_RISK = "RISK_POSITION_LOSS_LIMIT"
    NO_REFERENCE_PRICE = "RISK_NO_REFERENCE_PRICE"
    PRICE_COLLAR = "RISK_PRICE_COLLAR"
    HALTED = "RISK_HALTED"
    CHECK_ERROR = "RISK_CHECK_ERROR"


@dataclass(frozen=True, slots=True)
class OrderIntent:
    engine_id: EngineId
    instrument_id: str
    side: Side
    quantity: Decimal
    entry_price: Decimal
    stop_price: Decimal | None
    fee_rate: Decimal
    reduces_exposure: bool = False
    # independent price at decision time (book mid), checked against ``entry_price`` (collar)
    reference_price: Decimal | None = None


@dataclass(frozen=True, slots=True)
class AccountState:
    engine_id: EngineId
    equity: Decimal
    start_of_day_equity: Decimal
    peak_equity: Decimal
    open_positions: int
    gross_notional: Decimal
    consecutive_losses: int
    last_data_available_ns: int


@dataclass(frozen=True, slots=True)
class RiskApproval:
    planned_loss: Decimal
    notional: Decimal
    leverage_after: Decimal


class RiskEngine:
    def __init__(self, engine_id: EngineId, limits: RiskLimits) -> None:
        self._engine_id = engine_id
        self._limits = limits
        self._pinned = limits.fingerprint()
        self._halted = False

    @property
    def limits(self) -> RiskLimits:
        """Read-only view: the model is frozen and its fingerprint is re-checked on every order."""
        return self._limits

    @property
    def limits_fingerprint(self) -> str:
        return self._pinned

    def breach(self, account: AccountState) -> RiskReason | None:
        """Loss limit currently breached by *open* exposure; the caller must flatten (fail-closed)."""
        try:
            lim = self._limits
            if account.equity <= 0 or account.start_of_day_equity <= 0 or account.peak_equity <= 0:
                return RiskReason.NON_POSITIVE_EQUITY
            if (
                account.start_of_day_equity - account.equity
            ) / account.start_of_day_equity >= lim.max_daily_loss:
                return RiskReason.DAILY_LOSS
            if (account.peak_equity - account.equity) / account.peak_equity >= lim.max_drawdown:
                return RiskReason.DRAWDOWN
        except Exception:
            return RiskReason.CHECK_ERROR
        return None

    def halt(self) -> None:
        """Emergency stop for this engine's simulated orders; irreversible for the process."""
        self._halted = True

    def check(self, order: OrderIntent, account: AccountState, now_ns: int) -> Result[RiskApproval]:
        try:
            return self._check(order, account, now_ns)
        except Exception as exc:  # fail closed on any defect
            return Result.failure(
                Outcome.ORDER_REFUSED, RiskReason.CHECK_ERROR, f"{type(exc).__name__}: {exc}"
            )

    def _refuse(self, reason: RiskReason, detail: str) -> Result[RiskApproval]:
        return Result.failure(Outcome.ORDER_REFUSED, reason, detail)

    def _check(self, order: OrderIntent, account: AccountState, now_ns: int) -> Result[RiskApproval]:  # noqa: PLR0911, PLR0912 (ordered checklist)
        lim = self._limits
        if self._halted:
            return self._refuse(RiskReason.HALTED, "engine halted")
        if lim.fingerprint() != self._pinned:
            return self._refuse(RiskReason.LIMITS_TAMPERED, "risk limits changed after construction")
        if order.engine_id is not self._engine_id or account.engine_id is not self._engine_id:
            return self._refuse(RiskReason.ENGINE_MISMATCH, "order or account belongs to another engine")
        values = (order.quantity, order.entry_price, order.fee_rate, account.equity)
        if (
            order.side is Side.NONE
            or any(not v.is_finite() for v in values)
            or order.quantity <= 0
            or order.entry_price <= 0
            or order.fee_rate < 0
        ):
            return self._refuse(RiskReason.INVALID_ORDER, "non-finite or non-positive order field")
        if account.equity <= 0 or account.start_of_day_equity <= 0 or account.peak_equity <= 0:
            return self._refuse(RiskReason.NON_POSITIVE_EQUITY, "equity must be positive")
        if now_ns - account.last_data_available_ns > lim.max_data_staleness_ns or (
            account.last_data_available_ns > now_ns
        ):
            return self._refuse(RiskReason.STALE_DATA, "market data stale or from the future")

        notional = order.quantity * order.entry_price
        if order.reduces_exposure:
            return Result.success(Outcome.ORDER_ACCEPTED, RiskApproval(Decimal(0), notional, Decimal(0)))
        ref = order.reference_price
        if ref is None or not ref.is_finite() or ref <= 0:
            return self._refuse(RiskReason.NO_REFERENCE_PRICE, "entry without an independent reference price")
        deviation = abs(order.entry_price - ref) / ref
        if deviation > lim.max_price_deviation:
            return self._refuse(RiskReason.PRICE_COLLAR, f"entry price {deviation:.4%} away from reference")

        daily_loss = (account.start_of_day_equity - account.equity) / account.start_of_day_equity
        if daily_loss >= lim.max_daily_loss:
            return self._refuse(RiskReason.DAILY_LOSS, f"daily loss {daily_loss:.4%}")
        drawdown = (account.peak_equity - account.equity) / account.peak_equity
        if drawdown >= lim.max_drawdown:
            return self._refuse(RiskReason.DRAWDOWN, f"drawdown {drawdown:.4%}")
        if account.consecutive_losses >= lim.max_consecutive_losses:
            return self._refuse(
                RiskReason.CONSECUTIVE_LOSSES, f"{account.consecutive_losses} losses in a row"
            )
        if account.open_positions >= lim.max_open_positions:
            return self._refuse(RiskReason.MAX_POSITIONS, f"{account.open_positions} open positions")
        if order.stop_price is None or not order.stop_price.is_finite() or order.stop_price <= 0:
            return self._refuse(RiskReason.NO_EXIT_SCENARIO, "entry without an explicit exit scenario")
        wrong_side = (order.side is Side.BUY and order.stop_price >= order.entry_price) or (
            order.side is Side.SELL and order.stop_price <= order.entry_price
        )
        if wrong_side:
            return self._refuse(RiskReason.NO_EXIT_SCENARIO, "stop is not on the loss side of the entry")
        if notional > lim.max_notional_usd:
            return self._refuse(RiskReason.NOTIONAL, f"notional {notional}")
        leverage_after = (account.gross_notional + notional) / account.equity
        if leverage_after > lim.max_leverage:
            return self._refuse(RiskReason.LEVERAGE, f"leverage {leverage_after:.2f}")
        stop_loss = abs(order.entry_price - order.stop_price) * order.quantity
        fees = (notional + order.stop_price * order.quantity) * order.fee_rate
        planned_loss = stop_loss + fees
        if planned_loss > lim.max_risk_per_position * account.equity:
            return self._refuse(RiskReason.POSITION_RISK, f"planned loss {planned_loss}")
        return Result.success(Outcome.ORDER_ACCEPTED, RiskApproval(planned_loss, notional, leverage_after))
