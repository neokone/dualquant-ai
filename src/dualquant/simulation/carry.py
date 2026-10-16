"""Carry costs: perpetual funding (Engine A) and overnight swaps (Engine B) (spec §4.2, §5.2, §10).

Nautilus' backtest exchange does not book funding or CFD swaps by itself, so this simulation
module debits/credits the venue account at each carry boundary for every open position:

    cost = |signed_qty| * multiplier * mid * rate_for_side * (3 on the triple weekday)

Sign convention: a positive rate is *paid* by the side holding the position.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

import pandas as pd
from nautilus_trader.backtest.config import SimulationModuleConfig
from nautilus_trader.backtest.modules import SimulationModule
from nautilus_trader.model.objects import Money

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
            rate = schedule.rate_long if position.signed_qty > 0 else schedule.rate_short
            qty = abs(Decimal(str(position.signed_qty)))
            cost = qty * schedule.multiplier * mid * rate * schedule.factor(boundary) * self._scale
            if cost != 0:
                self.exchange.adjust_account(Money(-cost, position.settlement_currency))
                self.ledger.append((boundary, key, cost))

    def log_diagnostics(self, logger: object) -> None:
        return None

    def reset(self) -> None:
        self._last_boundary.clear()
        self.ledger.clear()

    def total(self) -> Decimal:
        return sum((c for _, _, c in self.ledger), Decimal(0))
