"""GLFT market-making quotes with OFI protection, event by event (pure Python, no I/O).

Same rule as the research backtest ``research/hft/mm_as_ofi.py`` (Guéant, Lehalle and
Fernandez-Tapia 2013, closed form as in hftbacktest's tutorial; order flow imbalance of Cont,
Kukanov and Stoikov 2014), for engines that quote through a gateway (the gold ECN replay):

    half_spread = c1 + c2 * sigma / 2,   skew = c2 * sigma,
    reservation = mid + ofi_weight * forecast - skew * inventory / order_size.

Prices are in ticks inside, returned on the tick grid; a side is withheld when the OFI
forecast says it is about to be run over (``pull``).

Audit 02/11/2026 against hftbacktest's GLFT tutorial (the reference implementation):
- the reference re-estimates the trade-arrival intensity A and k continuously (last 10 min of
  trades, refit every 5 s); ``recalibrate=True`` does the same through ``on_trade`` instead of
  freezing the development-day values;
- the reference scales the inventory skew by ``adj2`` (0.05 in the tutorial); ``skew_adj`` is
  that factor. Its default stays 1.0 (the closed form) so existing replays are unchanged.
"""

from __future__ import annotations

import math
from collections import deque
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
    skew_adj: float = 1.0  # hftbacktest adj2; tutorial value 0.05
    recalibrate: bool = False  # rolling A, k as in the reference implementation
    calib_window_s: float = 600.0
    calib_every_s: float = 5.0
    calib_min_trades: int = 50


@dataclass(frozen=True, slots=True)
class Quote:
    bid: int | None  # ticks; None = do not quote this side
    ask: int | None
    half_spread: float
    forecast: float


class RollingIntensity:
    """lambda(delta) = A exp(-k delta) fitted on the trades of the last ``window_s`` seconds.

    Same estimator as hftbacktest's ``measure_trading_intensity`` + ``compute_coeff``: count the
    trades that reached at least ``delta`` ticks from the mid in force before them, divide by the
    window length, and regress log(rate) on delta for the depths with enough trades.
    """

    def __init__(self, window_s: float, min_trades: int, max_depth: int = 200) -> None:
        self.window_ns = int(window_s * SEC)
        self.min_trades = min_trades
        self.max_depth = max_depth
        self._trades: deque[tuple[int, int]] = deque()

    def add(self, now_ns: int, depth_ticks: float) -> None:
        d = int(abs(depth_ticks))
        if d < self.max_depth:
            self._trades.append((now_ns, d))
        while self._trades and self._trades[0][0] < now_ns - self.window_ns:
            self._trades.popleft()

    def fit(self) -> tuple[float, float] | None:
        if len(self._trades) < self.min_trades:
            return None
        hist = [0] * self.max_depth
        for _, d in self._trades:
            hist[d] += 1
        tail, acc = [0] * self.max_depth, 0
        for d in range(self.max_depth - 1, -1, -1):
            acc += hist[d]
            tail[d] = acc
        secs = self.window_ns / SEC
        xs = [d for d in range(1, self.max_depth) if tail[d] >= 10]
        if len(xs) < 2:
            return None
        ys = [math.log(tail[d] / secs) for d in xs]
        mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
        sxx = sum((x - mx) ** 2 for x in xs)
        slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True)) / sxx
        k = -slope
        if k <= 0:
            return None
        return math.exp(my - slope * mx), k


class GlftQuoter:
    def __init__(self, p: QuoterParams) -> None:
        self.p = p
        self.a, self.k = p.a, p.k
        self.c1, self.c2 = glft_coefficients(p.gamma, p.a, p.k)
        self.intensity = RollingIntensity(p.calib_window_s, p.calib_min_trades) if p.recalibrate else None
        self._next_fit_ns = 0
        self._mid = 0.0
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
        self._mid = mid
        sec = now_ns // SEC
        if self._sec is not None and sec != self._sec:
            gap = max(1, sec - self._sec)
            w = 1 - 0.5 ** (gap / self.p.vol_half_life_s)
            self.var += w * ((mid - self._sec_mid) ** 2 / gap - self.var)
        if self._sec != sec:
            self._sec, self._sec_mid = sec, mid

    def on_trade(self, now_ns: int, price_ticks: float) -> None:
        """Market trade print; feeds the rolling A, k estimate when ``recalibrate`` is on."""
        if self.intensity is None or self._mid <= 0:
            return
        self.intensity.add(now_ns, price_ticks - self._mid)
        if now_ns >= self._next_fit_ns:
            self._next_fit_ns = now_ns + int(self.p.calib_every_s * SEC)
            got = self.intensity.fit()
            if got is not None:
                self.a, self.k = got
                self.c1, self.c2 = glft_coefficients(self.p.gamma, self.a, self.k)

    def quote(self, bid: int, ask: int, inventory_lots: float) -> Quote:
        sigma = math.sqrt(self.var)
        half = self.c1 + 0.5 * self.c2 * sigma
        forecast = self.p.ofi_slope * (self.ofi / self.depth if self.depth > 0 else 0.0)
        skew = self.p.skew_adj * self.c2 * sigma * inventory_lots
        reservation = (bid + ask) / 2 + self.p.ofi_weight * forecast - skew
        b = min(math.floor(reservation - half), bid)
        a = max(math.ceil(reservation + half), ask)
        pull_bid = self.p.pull and forecast < -0.5 * half
        pull_ask = self.p.pull and forecast > 0.5 * half
        return Quote(None if pull_bid else b, None if pull_ask else a, half, forecast)
