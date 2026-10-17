"""Carry costs: perpetual funding (Engine A) and overnight swaps (Engine B) (spec §4.2, §5.2, §10).

Nautilus' backtest exchange does not book funding or CFD swaps by itself, so this simulation
module debits/credits the venue account at each carry boundary for every open position:

    cost = |signed_qty| * multiplier * mid * rate_for_side * (3 on the triple weekday)

Sign convention: a positive rate is *paid* by the side holding the position.
With an observed funding series (``rate_series``: boundary ns -> funding rate), longs pay the
rate and shorts receive it at that boundary; a boundary missing from the series stops the run
(fail closed) rather than silently booking zero.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from decimal import Decimal

import pandas as pd
from nautilus_trader.backtest.config import SimulationModuleConfig
from nautilus_trader.backtest.modules import SimulationModule
from nautilus_trader.model.objects import Money

from dualquant.common.errors import DataError, SystemFailure

NS_PER_HOUR = 3_600_000_000_000


@dataclass(frozen=True, slots=True)
class CarrySchedule:
    instrument_id: str
    interval_hours: int
    anchor_hour_utc: int
    rate_long: Decimal
    rate_short: Decimal
    multiplier: Decimal
    currency: str
    triple_weekday: int | None = None
    rate_series: tuple[tuple[int, Decimal], ...] = ()

    def rate_for(self, boundary_ns: int, long: bool) -> Decimal:
        if not self.rate_series:
            return self.rate_long if long else self.rate_short
        rate = dict(self.rate_series).get(boundary_ns)
        if rate is None:
            raise DataError(
                "FUNDING_MISSING", f"no observed funding rate at {pd.Timestamp(boundary_ns, tz='UTC')}"
            )
        return rate if long else -rate

    def boundary_at_or_before(self, ts_ns: int) -> int:
        anchor = self.anchor_hour_utc * NS_PER_HOUR
        step = self.interval_hours * NS_PER_HOUR
        return ((ts_ns - anchor) // step) * step + anchor

    def factor(self, boundary_ns: int) -> int:
        if self.triple_weekday is None:
            return 1
        return 3 if pd.Timestamp(boundary_ns, tz="UTC").isoweekday() == self.triple_weekday else 1


class CarryCostConfig(SimulationModuleConfig, frozen=True):  # type: ignore[misc,call-arg]
    pass


class CarryCostModule(SimulationModule):  # type: ignore[misc]
    def __init__(self, schedules: list[CarrySchedule], scale: Decimal = Decimal(1)) -> None:
        super().__init__(CarryCostConfig())
        self._schedules = {s.instrument_id: s for s in schedules}
        self._scale = scale
        self._last_boundary: dict[str, int] = {}
        self.ledger: list[tuple[int, str, Decimal]] = []

    def pre_process(self, data: object) -> None:
        return None

    def process(self, ts_now: int) -> None:
        for position in self.exchange.cache.positions_open():
            key = str(position.instrument_id)
            schedule = self._schedules.get(key)
            if schedule is None:
                continue
            boundary = schedule.boundary_at_or_before(ts_now)
            last = self._last_boundary.get(key)
            if last is None:
                # first observation: only boundaries crossed *after* the position exists count
                self._last_boundary[key] = max(boundary, schedule.boundary_at_or_before(position.ts_opened))
                continue
            if boundary <= last:
                continue
            self._last_boundary[key] = boundary
            if position.ts_opened > boundary:
                continue
            bid = self.exchange.best_bid_price(position.instrument_id)
            ask = self.exchange.best_ask_price(position.instrument_id)
            if bid is None or ask is None:
                raise RuntimeError(f"no market price to book carry for {key}")
            mid = (bid.as_decimal() + ask.as_decimal()) / 2
            rate = schedule.rate_for(boundary, position.signed_qty > 0)
            factor = 1 if schedule.rate_series else schedule.factor(boundary)
            qty = abs(Decimal(str(position.signed_qty)))
            cost = qty * schedule.multiplier * mid * rate * factor * self._scale
            if cost != 0:
                self.exchange.adjust_account(Money(-cost, position.settlement_currency))
                self.ledger.append((boundary, key, cost))

    def extend_rates(self, instrument_id: str, settlements: tuple[tuple[int, Decimal], ...]) -> int:
        """Add observed settlements to a live (paper) schedule; returns how many were new.

        Known settlements may be repeated but never changed, and only a schedule that already
        runs on an observed series can be extended (constant spec rates stay constant).
        """
        schedule = self._schedules.get(instrument_id)
        if schedule is None or not schedule.rate_series:
            raise SystemFailure("FUNDING_SCHEDULE", f"{instrument_id} has no observed funding series")
        known = dict(schedule.rate_series)
        new = {}
        for ts, rate in settlements:
            if ts in known:
                if known[ts] != rate:
                    raise SystemFailure(
                        "FUNDING_CONFLICT", f"settlement {ts} changed from {known[ts]} to {rate}"
                    )
                continue
            new[ts] = rate
        if new:
            merged = tuple(sorted({**known, **new}.items()))
            self._schedules[instrument_id] = replace(schedule, rate_series=merged)
        return len(new)

    def boundary_at_or_before(self, instrument_id: str, ts_ns: int) -> int:
        schedule = self._schedules.get(instrument_id)
        if schedule is None:
            raise SystemFailure("FUNDING_SCHEDULE", f"no carry schedule for {instrument_id}")
        return schedule.boundary_at_or_before(ts_ns)

    def known_until(self, instrument_id: str) -> int | None:
        """Latest settlement time (ns) with an observed rate, if any."""
        schedule = self._schedules.get(instrument_id)
        return schedule.rate_series[-1][0] if schedule is not None and schedule.rate_series else None

    def log_diagnostics(self, logger: object) -> None:
        return None

    def reset(self) -> None:
        self._last_boundary.clear()
        self.ledger.clear()

    def total(self) -> Decimal:
        return sum((c for _, _, c in self.ledger), Decimal(0))
