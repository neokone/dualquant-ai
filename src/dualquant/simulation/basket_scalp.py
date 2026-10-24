"""Gold basket scalping replay (H-XAU_BASKET_SCALP): several small positions in one direction,
all closed as soon as the basket's open profit reaches a dollar target.

Fills are at the recorded bid/ask of each tick (buys at the ask, sells at the bid) with no
latency and no slippage, which favours the rule. Margin is price x ounces / leverage; the broker
stop-out closes everything when equity falls under ``stop_out_level`` x used margin. The account
is ruined when its equity cannot carry one more position.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

SEC = 1_000_000_000


@dataclass(frozen=True, slots=True)
class BasketRule:
    capital_usd: float = 100.0
    leverage: float = 500.0
    oz_per_position: float = 1.0  # 0.01 lot of 100 oz
    max_positions: int = 5
    add_every_s: float = 10.0
    lookback_s: float = 60.0
    target_usd: float = 2.0
    stop_usd: float | None = 10.0  # None: no stop, only the broker stop-out
    stop_out_level: float = 0.5
    commission_per_lot_rt: float = 0.0  # USD per 100 oz, round trip, charged at the close


@dataclass(slots=True)
class BasketResult:
    equity_usd: float
    baskets: int = 0
    wins: int = 0
    stops: int = 0
    stop_outs: int = 0
    ruined_at_ns: int | None = None
    max_drawdown_usd: float = 0.0
    commission_usd: float = 0.0
    market_seconds: int = 0
    closes: list[tuple[int, float]] = field(default_factory=list)  # (t_ns, realised PnL)


def _close_reason(rule: BasketRule, open_pnl: float, equity: float, margin: float) -> str | None:
    if open_pnl >= rule.target_usd:
        return "win"
    if rule.stop_usd is not None and open_pnl <= -rule.stop_usd:
        return "stop"
    if equity < rule.stop_out_level * margin:
        return "stop_out"
    return None


class _Basket:
    """The open basket: its direction, entry prices and the time of the last addition."""

    def __init__(self, rule: BasketRule) -> None:
        self.rule = rule
        self.side = 0  # +1 long, -1 short, 0 flat
        self.entries: list[float] = []
        self.last_add = 0

    def open_pnl(self, bid: float, ask: float) -> float:
        if not self.entries:
            return 0.0
        exit_px = bid if self.side > 0 else ask
        return self.side * sum(exit_px - e for e in self.entries) * self.rule.oz_per_position

    def ounces(self) -> float:
        return self.rule.oz_per_position * len(self.entries)


def replay_basket(t_ns: np.ndarray, bid: np.ndarray, ask: np.ndarray, rule: BasketRule) -> BasketResult:
    res = BasketResult(equity_usd=rule.capital_usd)
    cash = peak = rule.capital_usd
    b = _Basket(rule)
    look, add_every = int(rule.lookback_s * SEC), int(rule.add_every_s * SEC)
    mid = (bid + ask) / 2
    j = 0  # index of the first tick inside the lookback window
    last_sec = -1
    for i in range(len(t_ns)):
        t = int(t_ns[i])
        res.market_seconds += t // SEC != last_sec
        last_sec = t // SEC
        while t_ns[j] < t - look:
            j += 1
        open_pnl = b.open_pnl(bid[i], ask[i])
        peak = max(peak, cash + open_pnl)
        res.max_drawdown_usd = max(res.max_drawdown_usd, peak - cash - open_pnl)
        if b.entries:
            margin = mid[i] * b.ounces() / rule.leverage
            reason = _close_reason(rule, open_pnl, cash + open_pnl, margin)
            if reason is not None:
                fee = rule.commission_per_lot_rt * b.ounces() / 100.0
                cash += open_pnl - fee
                res.commission_usd += fee
                res.baskets += 1
                res.wins += reason == "win"
                res.stops += reason == "stop"
                res.stop_outs += reason == "stop_out"
                res.closes.append((t, open_pnl - fee))
                b = _Basket(rule)
                continue
        if b.side == 0:
            move = mid[i] - mid[j]
            if t - int(t_ns[j]) < look // 2 or move == 0:  # too little history (start, gap) or no move
                continue
            b.side = 1 if move > 0 else -1
        if len(b.entries) >= rule.max_positions or (b.entries and t - b.last_add < add_every):
            continue
        need = mid[i] * (b.ounces() + rule.oz_per_position) / rule.leverage
        if cash + open_pnl < need:
            if not b.entries:
                res.ruined_at_ns = t
                break
            continue
        b.entries.append(float(ask[i] if b.side > 0 else bid[i]))
        b.last_add = t
    res.equity_usd = cash + b.open_pnl(bid[-1], ask[-1])  # an open basket is marked at the last tick
    return res
