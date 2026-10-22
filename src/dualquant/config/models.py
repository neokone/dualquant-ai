"""Typed, validated configuration (spec §6, §6.1, §0.3).

Rules enforced here:
- unknown fields are rejected (typos must fail loudly);
- no configuration file can select a real-money mode: LIVE paths are gated by an auditable
  state machine (later phase), never by a config flag;
- risk limits live in a separate, frozen model whose fingerprint is checked by the risk engine.
"""

from __future__ import annotations

import hashlib
import json
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from dualquant.common.events import EngineId


class ExecutionMode(StrEnum):
    RESEARCH = "RESEARCH"
    SYNTHETIC_TEST = "SYNTHETIC_TEST"
    BACKTEST = "BACKTEST"
    PAPER = "PAPER"
    SHADOW = "SHADOW"
    TESTNET = "TESTNET"
    LIVE_CANARY = "LIVE_CANARY"
    LIVE = "LIVE"
    LIVE_PAUSED = "LIVE_PAUSED"
    EMERGENCY_STOP = "EMERGENCY_STOP"


REAL_MONEY_MODES = frozenset({ExecutionMode.LIVE_CANARY, ExecutionMode.LIVE, ExecutionMode.LIVE_PAUSED})
CONFIG_SELECTABLE_MODES = frozenset(
    {
        ExecutionMode.RESEARCH,
        ExecutionMode.SYNTHETIC_TEST,
        ExecutionMode.BACKTEST,
        ExecutionMode.PAPER,
        ExecutionMode.SHADOW,
    }
)

Money = Annotated[Decimal, Field(gt=0, allow_inf_nan=False)]
Fraction = Annotated[Decimal, Field(gt=0, le=1, allow_inf_nan=False)]
Bps = Annotated[Decimal, Field(ge=0, le=1000, allow_inf_nan=False)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class GlobalConfig(_Strict):
    schema_version: str = "1.0.0"
    mode: ExecutionMode = ExecutionMode.SYNTHETIC_TEST
    seed: Annotated[int, Field(ge=0, lt=2**63)]
    data_root: Path
    reports_root: Path

    @field_validator("mode")
    @classmethod
    def _mode_selectable(cls, mode: ExecutionMode) -> ExecutionMode:
        if mode not in CONFIG_SELECTABLE_MODES:
            raise ValueError(
                f"mode {mode} cannot be selected from configuration; "
                "testnet and real-money modes require the promotion state machine"
            )
        return mode

    @field_validator("data_root", "reports_root")
    @classmethod
    def _durable_path(cls, path: Path) -> Path:
        resolved = path.expanduser()
        volatile = resolved.parts[:2] in (("/", "tmp"), ("/", "var")) or resolved.parts[:3] == (
            "/",
            "dev",
            "shm",
        )
        if volatile:
            raise ValueError(f"{path} is not a durable location (spec §8)")
        return resolved


class CostModel(_Strict):
    maker_fee_bps: Bps
    taker_fee_bps: Bps
    slippage_bps: Bps


class EngineAConfig(_Strict):
    engine_id: EngineId = EngineId.ENGINE_A_CRYPTO
    virtual_capital_usd: Money = Decimal("20")
    venue: str = Field(min_length=1)
    universe: tuple[str, ...] = Field(min_length=1)
    studied_leverage: tuple[Annotated[Decimal, Field(ge=1, le=125)], ...] = (Decimal(5), Decimal(20))
    costs: CostModel

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.engine_id is not EngineId.ENGINE_A_CRYPTO:
            raise ValueError("engine_a must be ENGINE_A_CRYPTO")
        if len(set(self.universe)) != len(self.universe):
            raise ValueError("duplicate instrument in universe")
        return self


class EngineBConfig(_Strict):
    engine_id: EngineId = EngineId.ENGINE_B_GOLD
    virtual_capital_usd: Money = Decimal("20")
    venue: str = Field(min_length=1)
    symbol: str = Field(min_length=1)
    instrument_kind: str = Field(pattern=r"^(CFD|FUTURE)$")
    reference_broker: str = Field(min_length=1)
    costs: CostModel

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.engine_id is not EngineId.ENGINE_B_GOLD:
            raise ValueError("engine_b must be ENGINE_B_GOLD")
        return self


class RiskLimits(_Strict):
    """Protected limits (spec §6, §15). Never writable by strategies or adaptation."""

    max_risk_per_position: Fraction
    max_daily_loss: Fraction
    max_drawdown: Fraction
    max_leverage: Annotated[Decimal, Field(ge=1, le=125, allow_inf_nan=False)]
    max_open_positions: Annotated[int, Field(ge=1, le=1000)]
    max_notional_usd: Money
    max_data_staleness_ns: Annotated[int, Field(gt=0)]
    max_consecutive_losses: Annotated[int, Field(ge=1)]
    # price collar: an entry is refused when its sizing price is this far from an independent
    # reference price (fat-finger, stale decision data, gap between decision and execution)
    max_price_deviation: Fraction
    # autonomous kill switch: this many venue rejections within the window trip it
    max_order_rejects: Annotated[int, Field(ge=1)]
    reject_window_ns: Annotated[int, Field(gt=0)]
    # total silence of the market data source that trips the kill switch (a real outage, longer
    # than the staleness limit that only blocks entries on late bars)
    heartbeat_timeout_ns: Annotated[int, Field(gt=0)]
    # what a tripped kill switch does with open positions (spec §17.6: explicit, tested policy)
    kill_switch_positions: Literal["KEEP_PROTECTIVE_STOPS", "FLATTEN"]

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.max_risk_per_position > self.max_daily_loss:
            raise ValueError("max_risk_per_position cannot exceed max_daily_loss")
        if self.max_daily_loss > self.max_drawdown:
            raise ValueError("max_daily_loss cannot exceed max_drawdown")
        if self.heartbeat_timeout_ns < self.max_data_staleness_ns:
            raise ValueError("heartbeat_timeout_ns cannot be shorter than max_data_staleness_ns")
        return self

    def fingerprint(self) -> str:
        body = json.dumps(self.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(body.encode()).hexdigest()


class PlatformLimits(_Strict):
    """Protected limits across all engines (warm-path portfolio supervision)."""

    max_daily_loss: Fraction  # combined equity versus combined start-of-day equity
    max_gross_notional_usd: Money
    max_gross_leverage: Annotated[Decimal, Field(ge=1, le=125, allow_inf_nan=False)]
    # an engine whose last snapshot is older than this is treated as lost (its scope trips)
    max_snapshot_age_ns: Annotated[int, Field(gt=0)]
    # local clock versus venue timestamps and the kernel error bound (ClockGuard)
    max_clock_error_ns: Annotated[int, Field(gt=0, le=60_000_000_000)]
    require_kernel_sync: bool

    def fingerprint(self) -> str:
        body = json.dumps(self.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(body.encode()).hexdigest()


class DualQuantConfig(_Strict):
    global_: GlobalConfig = Field(alias="global")
    engine_a: EngineAConfig
    engine_b: EngineBConfig
    risk_a: RiskLimits
    risk_b: RiskLimits
    risk_platform: PlatformLimits

    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)

    @model_validator(mode="after")
    def _check_platform(self) -> Self:
        p = self.risk_platform
        if p.max_gross_notional_usd < max(self.risk_a.max_notional_usd, self.risk_b.max_notional_usd):
            raise ValueError("platform max_gross_notional_usd is below one engine's own notional limit")
        if p.max_snapshot_age_ns < max(self.risk_a.heartbeat_timeout_ns, self.risk_b.heartbeat_timeout_ns):
            raise ValueError("platform max_snapshot_age_ns is shorter than an engine heartbeat timeout")
        return self
