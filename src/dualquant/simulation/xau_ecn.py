"""Engine B replay: GLFT market making on XAU/USD quotes through the FIX gateway, an LD4-like
latency and the simulated ECN liquidity provider.

Every quote follows the production path: ``GlftQuoter`` -> ``FixOrderGateway.submit_quote``
(kill switch, ACTIVE session, ``DualMmGuard`` = Python + Rust level-1 inventory guard) -> FIX
4.4 bytes over ``DelayedTransport`` (one-way latency on the replay clock) -> ``FixAcceptorSim``,
which fills a resting quote at its own price once the replayed market crosses it
(trade-through: without trade data there is no queue credit). Messages are delivered at their
own due times between two ticks, so a quote cannot fill before it reaches the venue.

When the guard's kill switch trips (inventory or drawdown), the gateway cancels every quote and
the replay flattens once with a reduce-only IOC order through the ordinary risk engine.

On synthetic ticks the verdict is SOFTWARE_TEST_ONLY: the run proves the path, not a strategy.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

import numpy as np

from dualquant.common.events import EngineId, Side
from dualquant.config.models import RiskLimits
from dualquant.data.xau_ticks import TICK, Ticks
from dualquant.fix.gateway import FixOrderGateway
from dualquant.fix.latency import DelayedTransport, ld4_latency
from dualquant.fix.session import FixSession, SeqStore, SessionState
from dualquant.fix.simulator import FixAcceptorSim
from dualquant.risk.kill_switch import KillSwitch, PositionPolicy
from dualquant.risk.mm_guard import DualMmGuard, MmLimits, MmReason, new_state
from dualquant.risk.native import SCALE
from dualquant.risk.risk_engine import AccountState, OrderIntent, RiskEngine
from dualquant.strategies.glft_quoter import GlftQuoter, QuoterParams

B = EngineId.ENGINE_B_GOLD
SEC = 1_000_000_000
GOLD_MINUTES_PER_YEAR = 252 * 1_380


@dataclass(frozen=True, slots=True)
class XauEcnConfig:
    quoter: QuoterParams
    order_oz: Decimal = Decimal("0.01")
    max_inventory_oz: Decimal = Decimal("0.04")
    kill_inventory_oz: Decimal = Decimal("0.05")
    kill_drawdown_usd: Decimal = Decimal("5")
    collar_bps: int = 20
    max_quotes_per_s: int = 20
    # MEASURED: Dukascopy MT5 demo probe 2026-10-29, 0.20 USD per oz and side (the former default,
    # an assumed 10 USD per million traded, was 0.024 USD/oz at 2,400 USD: 8x too cheap)
    commission_per_oz: float = 0.20
    latency_mean_ns: int = 100_000  # ASSUMPTION: LD4 one way, see dualquant.fix.latency
    latency_jitter_ns: int = 20_000
    seed: int = 7


@dataclass(slots=True)
class ReplayResult:
    net_usd: float
    commission_usd: float
    fills: list[tuple[int, int, float, float]]  # (t_ns, side, price, mid before)
    equity_1s: list[float]  # equity at the first tick of each second that has a tick
    equity_sec: list[int]  # the second (UTC epoch) of each entry of equity_1s
    kills: int
    quotes_sent: int
    quotes_refused: dict[str, int]
    guard_divergences: int
    max_abs_inventory_oz: float
    fill_before_latency: int  # must stay 0
    events: list[dict[str, Any]] = field(default_factory=list)


class _Clock:
    def __init__(self, ns: int) -> None:
        self.ns = ns

    def __call__(self) -> int:
        return self.ns


def replay(ticks: Ticks, cfg: XauEcnConfig, risk_limits: RiskLimits, store: Path) -> ReplayResult:  # noqa: PLR0912, PLR0915 (one event loop)
    clock = _Clock(int(ticks.t_ns[0]) - SEC)
    latency = ld4_latency(cfg.seed, cfg.latency_mean_ns, cfg.latency_jitter_ns)
    client, venue = DelayedTransport.pair(clock, latency)
    mid0 = Decimal(str(round((ticks.bid[0] + ticks.ask[0]) / 2, 2)))
    lp = FixAcceptorSim(venue, comp_id="ECN", clock_ns=clock, price=mid0)
    session = FixSession("DUALQUANT", "ECN", client, SeqStore(store), clock_ns=clock, heartbeat_s=30)
    switch = KillSwitch(PositionPolicy.KEEP_PROTECTIVE_STOPS)
    oz = SCALE
    limits = MmLimits(
        max_order_qty=int(cfg.order_oz * oz),
        max_inventory=int(cfg.max_inventory_oz * oz),
        max_notional=int(cfg.order_oz * mid0 * 2 * SCALE),  # USD at SCALE: twice one quote
        collar_bps=cfg.collar_bps,
        max_orders_per_window=cfg.max_quotes_per_s,
        window_ns=SEC,
        kill_inventory=int(cfg.kill_inventory_oz * oz),
        kill_drawdown=int(cfg.kill_drawdown_usd * SCALE),
    )
    guard = DualMmGuard(limits, new_state(int(mid0 * SCALE), 0))
    events: list[dict[str, Any]] = []
    gw = FixOrderGateway(
        session,
        RiskEngine(B, risk_limits),
        B,
        switch,
        symbol="XAU/USD",
        venue="ECN_LD4_SIM",
        strategy="xau_glft",
        clock_ns=clock,
        on_event=lambda kind, body: events.append({"kind": kind, **body}) if kind != "EXECUTION" else None,
        mm_guard=guard,
    )
    sent_at: dict[str, int] = {}

    def advance(until: int) -> None:
        """Deliver every message due before ``until`` at its own time, then move to ``until``."""
        while True:
            pending = (venue.next_due(), client.next_due())
            due = [d for d in pending if d is not None and d <= until]
            if not due:
                break
            clock.ns = max(clock.ns, min(due))
            lp.pump()
            session.poll()
            if (venue.next_due(), client.next_due()) == pending:
                break  # nobody reads (a session that went down): stop instead of spinning
        clock.ns = until
        lp.pump()
        session.poll()

    session.logon()
    deadline = int(ticks.t_ns[0]) - 10_000_000  # the logon round trip must end before the first tick
    while session.state is not SessionState.ACTIVE and clock.ns < deadline:
        advance(min(clock.ns + 10_000_000, deadline))
    if session.state is not SessionState.ACTIVE:
        raise RuntimeError(f"FIX logon failed: {session.state} {events[-3:]}")

    quoter = GlftQuoter(cfg.quoter)
    fills: list[tuple[int, int, float, float]] = []
    seen_fill: dict[str, Decimal] = {}
    cash, commission, kills, flattened = 0.0, 0.0, 0, False
    refused: dict[str, int] = {}
    equity_1s: list[float] = []
    equity_sec: list[int] = []
    last_sec, sent, max_inv, early = -1, 0, 0.0, 0
    working: dict[Side, str] = {}
    watch: set[str] = set()  # orders whose fills are not all booked yet
    prev_mid = float(mid0)
    rows = zip(ticks.t_ns, ticks.bid, ticks.ask, ticks.bid_qty, ticks.ask_qty, strict=True)
    for t, bid, ask, bq, aq in rows:
        advance(int(t))
        lp.cross_quotes(Decimal(str(bid)), Decimal(str(ask)))
        advance(int(t))
        mid = (bid + ask) / 2
        # fills reported since the last tick
        for o in [gw.orders[c] for c in watch]:
            if not o.is_open:
                watch.discard(o.cl_ord_id)
            done = seen_fill.get(o.cl_ord_id, Decimal(0))
            if o.cum_qty > done:
                qty = o.cum_qty - done
                px = float(o.fills[-1][1])
                sign = 1 if o.side is Side.BUY else -1
                cash -= sign * float(qty) * px
                commission += float(qty) * cfg.commission_per_oz
                fills.append((int(t), sign, px, prev_mid))
                if int(t) < sent_at.get(o.cl_ord_id, 0) + cfg.latency_mean_ns - 4 * cfg.latency_jitter_ns:
                    early += 1
                seen_fill[o.cl_ord_id] = o.cum_qty
        position = float(gw.net_position())
        max_inv = max(max_inv, abs(position))
        equity = cash + position * mid - commission
        sec = int(t) // SEC
        if sec != last_sec:
            equity_1s.append(equity)
            equity_sec.append(sec)
            last_sec = sec
        reason = gw.mark(Decimal(str(round(mid, 4))), Decimal(str(round(equity, 6))))
        if reason is not MmReason.ACCEPTED or switch.blocking(gw.context) is not None:
            if not flattened:
                kills += 1
                flattened = True
                net = gw.net_position()
                if net != 0:
                    side = Side.SELL if net > 0 else Side.BUY
                    exit_ = OrderIntent(
                        B, "XAU/USD.SIM", side, abs(net), Decimal(str(mid)), None, Decimal("0.0001"),
                        reduces_exposure=True, reference_price=Decimal(str(mid)),
                    )  # fmt: skip
                    lp.price = Decimal(str(bid if side is Side.SELL else ask))
                    acct = AccountState(B, Decimal(100), Decimal(100), Decimal(100), 1, Decimal(0), 0, int(t))
                    if gw.submit(exit_, acct).ok:
                        watch.add(next(reversed(gw.orders)))
            prev_mid = mid
            continue
        b_tick, a_tick = round(bid / TICK), round(ask / TICK)
        quoter.on_book(int(t), b_tick, a_tick, float(bq), float(aq))
        q = quoter.quote(b_tick, a_tick, position / float(cfg.order_oz))
        for side, want in ((Side.BUY, q.bid), (Side.SELL, q.ask)):
            cur = working.get(side)
            order = gw.orders.get(cur) if cur else None
            if order is not None and order.is_open:
                if want is not None and order.price == Decimal(want) * Decimal("0.01"):
                    continue
                if order.status != "PENDING_CANCEL":
                    gw.cancel(order.cl_ord_id)
                continue  # a new quote waits for the cancel to be acknowledged
            if want is None:
                continue
            price = Decimal(want) * Decimal("0.01")
            res = gw.submit_quote(side, cfg.order_oz, price)
            if res.ok:
                sent += 1
                cl = next(reversed(gw.orders))
                working[side], sent_at[cl] = cl, clock.ns
                watch.add(cl)
            else:
                key = res.detail or res.reason_code or "UNKNOWN"
                refused[key] = refused.get(key, 0) + 1
        prev_mid = mid
    final_mid = (ticks.bid[-1] + ticks.ask[-1]) / 2
    net = cash + float(gw.net_position()) * final_mid - commission
    return ReplayResult(
        round(net, 6), round(commission, 6), fills, equity_1s, equity_sec, kills, sent, refused,
        guard.divergences, max_inv, early, events[-50:],
    )  # fmt: skip


def metrics(res: ReplayResult, ticks: Ticks) -> dict[str, float]:
    mids = (ticks.bid + ticks.ask) / 2
    out: dict[str, float] = {
        "net_usd": res.net_usd,
        "commission_usd": res.commission_usd,
        "fills": len(res.fills),
        "quotes_sent": res.quotes_sent,
        "kills": res.kills,
        "guard_divergences": res.guard_divergences,
        "max_abs_inventory_oz": res.max_abs_inventory_oz,
        "fills_before_latency": res.fill_before_latency,
    }
    if res.fills:
        f = np.array([(t, s, p, m) for t, s, p, m in res.fills])
        out["spread_capture_usd"] = round(float(np.mean(f[:, 1] * (f[:, 3] - f[:, 2]))), 4)
        for h in (1, 10, 60):
            k = np.clip(np.searchsorted(ticks.t_ns, f[:, 0] + h * SEC, side="right") - 1, 0, len(mids) - 1)
            out[f"markout_{h}s_usd"] = round(float(np.mean(f[:, 1] * (mids[k] - f[:, 2]))), 4)
    # equity on the clock: last value at or before each minute boundary (seconds without a tick
    # are not in equity_1s, so taking every 60th entry would mix minutes of unequal length)
    per_min = np.array([])
    if len(res.equity_sec) > 1:
        sec, eq = np.asarray(res.equity_sec), np.asarray(res.equity_1s)
        edges = np.arange(sec[0] - sec[0] % 60 + 60, sec[-1] + 1, 60)
        if len(edges) > 2:
            per_min = np.diff(eq[np.searchsorted(sec, edges, side="right") - 1])
    sd = float(per_min.std()) if len(per_min) > 2 else 0.0
    out["sharpe_per_minute"] = round(float(per_min.mean()) / sd, 4) if sd > 0 else 0.0
    # gold trades about 23 h a day, 5 days a week: 252 x 1,380 minutes, not 525,600 (24/7)
    out["sharpe_annualised"] = round(out["sharpe_per_minute"] * math.sqrt(GOLD_MINUTES_PER_YEAR), 2)
    return out
