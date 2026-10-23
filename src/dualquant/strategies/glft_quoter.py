"""GLFT market-making quotes with OFI protection, event by event (pure Python, no I/O).

Same rule as the research backtest ``research/hft/mm_as_ofi.py`` (Guéant, Lehalle and
Fernandez-Tapia 2013, closed form as in hftbacktest's tutorial; order flow imbalance of Cont,
Kukanov and Stoikov 2014), for engines that quote through a gateway (the gold ECN replay):

    half_spread = c1 + c2 * sigma / 2,   skew = c2 * sigma,
    reservation = mid + ofi_weight * forecast - skew * inventory / order_size.

Prices are in ticks inside, returned on the tick grid; a side is withheld when the OFI
forecast says it is about to be run over (``pull``).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

SEC = 1_000_000_000


def glft_coefficients(gamma: float, a: float, k: float) -> tuple[float, float]:
    if gamma <= 0 or a <= 0 or k <= 0:
        raise ValueError("gamma, A and k must be positive")
    c1 = math.log(1 + gamma / k) / gamma
    c2 = math.sqrt(gamma / (2 * a * k) * (1 + gamma / k) ** (k / gamma + 1))
    return c1, c2


@dataclass(frozen=True, slots=True)
class QuoterParams:
    gamma: float
    a: float  # trades per second reaching one tick from the mid
    k: float  # per tick
    sigma0: float  # initial 1 s volatility, ticks
    ofi_slope: float  # next-second mid change (ticks) per unit of normalised OFI
    ofi_weight: float = 1.0
    pull: bool = True
    tau_s: float = 1.0  # OFI and depth decay
    vol_half_life_s: float = 300.0


@dataclass(frozen=True, slots=True)
class Quote:
    bid: int | None  # ticks; None = do not quote this side
    ask: int | None
    half_spread: float
    forecast: float


class GlftQuoter:
    def __init__(self, p: QuoterParams) -> None:
        self.p = p
        self.c1, self.c2 = glft_coefficients(p.gamma, p.a, p.k)
        self.var = p.sigma0 * p.sigma0
        self.ofi = 0.0
        self.depth = 0.0
        self._prev: tuple[int, int, float, float] | None = None
        self._last_ns = 0
        self._sec: int | None = None
        self._sec_mid = 0.0

    def on_book(self, now_ns: int, bid: int, ask: int, bid_qty: float, ask_qty: float) -> None:
        if ask <= bid:
            return
        mid = (bid + ask) / 2
        if self._prev is not None:
            pb, pa, pbq, paq = self._prev
            e = bid_qty * (bid >= pb) - pbq * (bid <= pb) + paq * (ask >= pa) - ask_qty * (ask <= pa)
            decay = math.exp(-(now_ns - self._last_ns) / (self.p.tau_s * SEC))
            self.ofi = self.ofi * decay + e
            top = (bid_qty + ask_qty) / 2
            self.depth = self.depth * decay + (1 - decay) * top if self.depth > 0 else top
        self._prev, self._last_ns = (bid, ask, bid_qty, ask_qty), now_ns
        sec = now_ns // SEC
        if self._sec is not None and sec != self._sec:
            gap = max(1, sec - self._sec)
            w = 1 - 0.5 ** (gap / self.p.vol_half_life_s)
            self.var += w * ((mid - self._sec_mid) ** 2 / gap - self.var)
        if self._sec != sec:
            self._sec, self._sec_mid = sec, mid

    def quote(self, bid: int, ask: int, inventory_lots: float) -> Quote:
        sigma = math.sqrt(self.var)
        half = self.c1 + 0.5 * self.c2 * sigma
        forecast = self.p.ofi_slope * (self.ofi / self.depth if self.depth > 0 else 0.0)
        reservation = (bid + ask) / 2 + self.p.ofi_weight * forecast - self.c2 * sigma * inventory_lots
        b = min(math.floor(reservation - half), bid)
        a = max(math.ceil(reservation + half), ask)
        pull_bid = self.p.pull and forecast < -0.5 * half
        pull_ask = self.p.pull and forecast > 0.5 * half
        return Quote(None if pull_bid else b, None if pull_ask else a, half, forecast)
