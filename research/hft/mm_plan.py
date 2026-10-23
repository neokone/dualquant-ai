"""Pre-registered grids of H-MM_AS_OFI and H-MM_SPOT_MEXC (no dependency: shared with the
reservation script, which runs in the project environment, and the backtests, which run in the
hftbacktest environment)."""

from __future__ import annotations

from itertools import product

GAMMAS = (0.01, 0.05, 0.2, 1.0)
OFI_WEIGHTS = (0.0, 1.0, 3.0)
PULLS = (0, 1)
LATENCIES_MS = (5, 400)
GRID = [
    {"gamma": g, "ofi_weight": w, "pull": p, "latency_ms": lat}
    for lat, g, w, p in product(LATENCIES_MS, GAMMAS, OFI_WEIGHTS, PULLS)
]  # 48 settings

FUTURES_DEV = ("2026-07-01", "2026-08-01")
FUTURES_TEST = ("2026-09-01", "2026-10-01")
MAKER_SCENARIOS = (0.0, 0.0001)  # selection on the first (maker 0 %), the second reported

# H-MM_LEADLAG_OKX: GLFT on MEXC Spot protected by the OKX lead (no OFI term)
LEAD_GAMMAS = (0.05, 0.2, 1.0)
LEAD_WEIGHTS = (0.5, 1.0)
LEAD_PULLS = (0.25, 0.5, 1.0)  # pull a side when the lead signal exceeds this share of the half spread
LEAD_GRID = [
    {"gamma": g, "lead_weight": w, "pull_threshold": p, "latency_ms": lat}
    for lat, g, w, p in product(LATENCIES_MS, LEAD_GAMMAS, LEAD_WEIGHTS, LEAD_PULLS)
]  # 36 settings per asset
LEAD_HALF_LIFE_S = 60.0
