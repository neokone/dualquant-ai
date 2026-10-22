"""Warm-path portfolio supervision across engines (HFT document §7.2, spec §6.2).

Each engine publishes an ``EngineSnapshot`` after every decision. The supervisor never sees
orders and never trades: it aggregates the snapshots and, on a breach of the protected
``PlatformLimits``, trips the shared kill switch at the PLATFORM scope (no new entry on any
engine, reduce-only everywhere). An engine whose snapshots stop is tripped at its own scope.

Engines keep their own capital and limits; the platform limits are a second, independent
line of defence that holds even if one engine's own checks fail.
"""

from __future__ import annotations

import math
import threading
from dataclasses import dataclass
from decimal import Decimal

from dualquant.config.models import PlatformLimits
from dualquant.risk.kill_switch import KillSwitch, Scope


@dataclass(frozen=True, slots=True)
class EngineSnapshot:
    engine_id: str
    equity: Decimal
    start_of_day_equity: Decimal
    gross_notional: Decimal  # absolute open notional, settlement currency (USD)
    at_ns: int


@dataclass(frozen=True, slots=True)
class PortfolioView:
    equity: Decimal
    start_of_day_equity: Decimal
    gross_notional: Decimal
    daily_loss: Decimal  # fraction of the combined start-of-day equity, >= 0
    gross_leverage: Decimal


def _finite(*values: Decimal) -> bool:
    return all(v.is_finite() for v in values)


class PortfolioSupervisor:
    def __init__(self, limits: PlatformLimits, switch: KillSwitch, engines: tuple[str, ...]) -> None:
        if not engines or len(set(engines)) != len(engines):
            raise ValueError("the supervised engines must be distinct and non-empty")
        self.limits, self.switch, self.engines = limits, switch, engines
        self._lock = threading.Lock()
        self._last: dict[str, EngineSnapshot] = {}

    def update(self, snap: EngineSnapshot) -> None:
        """Record a snapshot; a malformed one is a failure of that engine (fail closed)."""
        if snap.engine_id not in self.engines:
            raise ValueError(f"unsupervised engine {snap.engine_id}")
        if not _finite(snap.equity, snap.start_of_day_equity, snap.gross_notional) or snap.gross_notional < 0:
            self.switch.trip(Scope.ENGINE, snap.engine_id, "SUPERVISOR: malformed snapshot", snap.at_ns)
            return
        with self._lock:
            previous = self._last.get(snap.engine_id)
            if previous is None or snap.at_ns >= previous.at_ns:
                self._last[snap.engine_id] = snap

    def view(self) -> PortfolioView | None:
        with self._lock:
            snaps = list(self._last.values())
        if not snaps:
            return None
        equity = sum((s.equity for s in snaps), Decimal(0))
        sod = sum((s.start_of_day_equity for s in snaps), Decimal(0))
        gross = sum((s.gross_notional for s in snaps), Decimal(0))
        loss = max(Decimal(0), (sod - equity) / sod) if sod > 0 else Decimal(1)
        leverage = gross / equity if equity > 0 else Decimal("Infinity")
        return PortfolioView(equity, sod, gross, loss, leverage)

    def check(self, now_ns: int) -> list[str]:
        """Evaluate every platform limit; returns the reasons that tripped (empty if none)."""
        lim, tripped = self.limits, []
        with self._lock:
            last = dict(self._last)
        for engine in self.engines:
            snap = last.get(engine)
            if snap is not None and now_ns - snap.at_ns > lim.max_snapshot_age_ns:
                age = (now_ns - snap.at_ns) / 1e9
                if self.switch.trip(Scope.ENGINE, engine, f"SUPERVISOR: no snapshot for {age:.0f} s", now_ns):
                    tripped.append(f"{engine}: stale")
        view = self.view()
        if view is None:
            return tripped
        reasons = []
        if view.equity <= 0 or view.start_of_day_equity <= 0:
            reasons.append(f"non-positive combined equity {view.equity}")
        if view.daily_loss >= lim.max_daily_loss:
            reasons.append(f"daily loss {view.daily_loss:.4%} >= {lim.max_daily_loss:.2%}")
        if view.gross_notional > lim.max_gross_notional_usd:
            reasons.append(f"gross notional {view.gross_notional} > {lim.max_gross_notional_usd} USD")
        if not math.isfinite(view.gross_leverage) or view.gross_leverage > lim.max_gross_leverage:
            reasons.append(f"gross leverage {view.gross_leverage:.2f} > {lim.max_gross_leverage}")
        if reasons and self.switch.trip(Scope.PLATFORM, "*", "PORTFOLIO: " + "; ".join(reasons), now_ns):
            tripped += reasons
        return tripped
