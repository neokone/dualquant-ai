"""XAU/USD top-of-book ticks for Engine B: a reader for Dukascopy ``.bi5`` hour files, a dynamic
ECN spread model and a synthetic generator for software tests.

Data. Dukascopy's terms of use (consulted 2026-10-23, sections 2-4) forbid robots and scrapers
and building a database from the website without written consent, and license downloads for
personal, non-commercial use only. This project therefore never downloads them: ``read_bi5``
reads files a person exported under an agreement with Dukascopy (or any feed converted to the
same layout). Each record is 20 bytes, big-endian: milliseconds into the hour (uint32), ask and
bid in points (uint32, 10^-3 USD for XAU/USD), ask and bid volume (float32, millions).

MetaTrader 5. ``read_mt5_csv`` reads the day files ``scripts/export_mt5_ticks.py`` writes from a
terminal logged in to a demo account (the account holder's own broker quotes). MT5 stamps ticks
in the broker's server time written as UTC; the manifest's ``server_offset_hours`` converts them
back. Retail CFD ticks carry no top-of-book sizes, so both sizes are set to 1: the OFI then only
sees price moves. ``daily_break_hour_utc`` reports where each day's longest pause starts (the
daily maintenance break), so a wrong offset or a daylight-saving shift shows up as a moved break.

ECN spread. ``EcnSpreadModel`` rebuilds the quote an LD4 ECN would show around a mid: a floor
plus a term in the short-term volatility, wider outside the London and New York sessions,
clipped to [0.10, 0.30] USD (the 0.1 to 0.3 range requested by Roi on 2026-10-23, read as USD
per ounce: at one pip of 0.01 USD the range would be below the 0.01 tick).

Synthetic ticks (``synthetic_xau``) are for software tests only: their results carry the
SOFTWARE_TEST_ONLY verdict and say nothing about a strategy (project rule).
"""

from __future__ import annotations

import csv
import gzip
import hashlib
import json
import lzma
import math
import struct
from dataclasses import dataclass
from pathlib import Path

import numpy as np

POINT = 1e-3  # XAU/USD point in Dukascopy files
TICK = 0.01  # quote grid used by the engine
_REC = struct.Struct(">IIIff")


@dataclass(frozen=True, slots=True)
class Ticks:
    t_ns: np.ndarray  # int64, strictly increasing
    bid: np.ndarray
    ask: np.ndarray
    bid_qty: np.ndarray  # ounces
    ask_qty: np.ndarray

    def __len__(self) -> int:
        return len(self.t_ns)


def read_bi5(path: Path, hour_start_ns: int, point: float = POINT) -> Ticks:
    raw = lzma.decompress(path.read_bytes()) if path.stat().st_size else b""
    if len(raw) % _REC.size:
        raise ValueError(f"{path}: {len(raw)} bytes is not a whole number of records")
    rows = [_REC.unpack_from(raw, i) for i in range(0, len(raw), _REC.size)]
    if not rows:
        return Ticks(*(np.empty(0) for _ in range(5)))
    a = np.array(rows, dtype=float)
    t = hour_start_ns + a[:, 0].astype(np.int64) * 1_000_000
    ask, bid = a[:, 1] * point, a[:, 2] * point
    ok = (ask > bid) & (bid > 0) & np.concatenate([[True], np.diff(t) > 0])
    oz = 1e6  # volumes are in millions of ounces for metals
    return Ticks(t[ok], bid[ok], ask[ok], a[ok, 4] * oz, a[ok, 3] * oz)


def read_mt5_csv(path: Path, server_offset_hours: float) -> Ticks:
    """One exported day: UTC times, duplicates in time and crossed or empty quotes dropped."""
    with gzip.open(path, "rt", encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        return Ticks(*(np.empty(0) for _ in range(5)))
    t_ms = np.array([int(r["time_msc"]) for r in rows], dtype=np.int64)
    bid = np.array([float(r["bid"]) for r in rows])
    ask = np.array([float(r["ask"]) for r in rows])
    t = (t_ms - round(server_offset_hours * 3_600_000)) * 1_000_000
    ok = (ask > bid) & (bid > 0) & np.concatenate([[True], np.diff(t) > 0])
    ones = np.ones(int(ok.sum()))
    return Ticks(t[ok], bid[ok], ask[ok], ones, ones.copy())


def read_mt5_dir(directory: Path) -> tuple[Ticks, dict[str, object]]:
    """Every day file of an export, checked against its manifest (SHA-256), joined in time."""
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    offset = float(manifest["server_offset_hours"])
    parts = []
    for name, meta in sorted(manifest["files"].items()):
        path = directory / name
        if hashlib.sha256(path.read_bytes()).hexdigest() != meta["sha256"]:
            raise ValueError(f"{path}: SHA-256 differs from the manifest")
        parts.append(read_mt5_csv(path, offset))
    cols = [
        np.concatenate([getattr(p, c) for p in parts]) for c in ("t_ns", "bid", "ask", "bid_qty", "ask_qty")
    ]
    ticks = Ticks(*cols)
    if len(ticks) and np.any(np.diff(ticks.t_ns) <= 0):
        raise ValueError(f"{directory}: day files overlap in time")
    return ticks, manifest


def daily_break_hour_utc(ticks: Ticks) -> dict[str, float]:
    """UTC day -> hour (fractional) at which that day's longest gap between ticks starts."""
    out: dict[str, float] = {}
    if len(ticks) < 2:
        return out
    day = ticks.t_ns // 86_400_000_000_000
    gaps = np.diff(ticks.t_ns)
    for d in np.unique(day[:-1]):
        idx = np.flatnonzero(day[:-1] == d)
        i = idx[np.argmax(gaps[idx])]
        key = np.datetime64(int(d), "D").astype(str)
        out[key] = round(float(ticks.t_ns[i] % 86_400_000_000_000) / 3.6e12, 2)
    return out


@dataclass(frozen=True, slots=True)
class EcnSpreadModel:
    floor: float = 0.10
    cap: float = 0.30
    base: float = 0.12
    vol_coef: float = 0.8  # USD of spread per USD of 1 s mid standard deviation
    off_session: float = 0.06  # added outside 07:00-21:00 UTC (London open to New York close)

    def spread(self, t_ns: int, sigma_1s: float) -> float:
        hour = (t_ns // 3_600_000_000_000) % 24
        s = self.base + self.vol_coef * sigma_1s + (0.0 if 7 <= hour < 21 else self.off_session)
        return min(self.cap, max(self.floor, s))

    def apply(self, ticks: Ticks) -> Ticks:
        """Same mids, ECN spread on the tick grid; volatility from the previous 60 s (causal)."""
        mid = (ticks.bid + ticks.ask) / 2
        bid, ask = np.empty_like(mid), np.empty_like(mid)
        var, last_s, last_mid = 0.0, -1, mid[0] if len(mid) else 0.0
        for i, (t, m) in enumerate(zip(ticks.t_ns, mid, strict=True)):
            sec = t // 1_000_000_000
            if sec != last_s:
                if last_s >= 0:
                    gap = max(1, sec - last_s)
                    var += (1 - 0.5 ** (gap / 60)) * ((m - last_mid) ** 2 / gap - var)
                last_s, last_mid = sec, m
            width = round(self.spread(int(t), math.sqrt(var)) / TICK)  # whole ticks, within the clip
            low = math.floor((m - width * TICK / 2) / TICK + 0.5)  # nearest grid point to centre it
            bid[i], ask[i] = low * TICK, (low + width) * TICK
        return Ticks(ticks.t_ns, np.round(bid, 2), np.round(ask, 2), ticks.bid_qty, ticks.ask_qty)


def synthetic_xau(seed: int, start_ns: int, hours: float, *, price: float = 4_000.0) -> Ticks:
    """Mids with session-dependent volatility and occasional jumps, Poisson tick times, random
    top-of-book sizes. Software tests only."""
    rng = np.random.default_rng(seed)
    n = int(hours * 3600 * 4)  # about four quotes per second
    dt = rng.exponential(0.25, n)
    t = start_ns + np.cumsum(dt * 1e9).astype(np.int64)
    t = np.maximum.accumulate(t + np.arange(n))  # strictly increasing
    hour = (t // 3_600_000_000_000) % 24
    vol = np.where((hour >= 7) & (hour < 21), 0.035, 0.015) * np.sqrt(dt)  # USD per sqrt(s)
    jumps = rng.random(n) < 2e-4
    steps = rng.normal(0, 1, n) * vol + jumps * rng.normal(0, 1.5, n)
    mid = price + np.cumsum(steps)
    half = 0.10
    qty = rng.choice([10.0, 50.0, 100.0, 200.0], size=(n, 2))
    return Ticks(t, np.round(mid - half, 2), np.round(mid + half, 2), qty[:, 0], qty[:, 1])
