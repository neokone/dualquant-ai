"""Diagnostic H-XAU_SIGNAL_VS_COST: gross Dukascopy move after Bybit book forecasts, before any cost.

Uses the 10 s forecast of H-XAU_BYBIT_BOOK_LEAD (same features, fit on the same in-sample
weeks) and its 1 h placebo; for each pre-set threshold, signals at least H apart, gross move of
the Dukascopy mid in the forecast direction from decision + 100 ms to + H.

Run: python scripts/run_xau_signal_vs_cost.py <Dukascopy MT5 export dir> <Bybit top dir>
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from run_xau_bitget_flow import END, LATENCY, SEC, SPLIT, STEP, at  # noqa: E402
from run_xau_bybit_book import features, read_bybit  # noqa: E402

from dualquant.data.xau_ticks import read_mt5_dir  # noqa: E402

THRESHOLDS = (0.02, 0.05, 0.10, 0.20, 0.40)
HOLDS_S = (1, 5, 10, 30, 60)


def gross(
    g: np.ndarray, pred: np.ndarray, t: np.ndarray, mid: np.ndarray, c: float, h: int
) -> dict[str, float]:
    moves = []
    busy = -1
    for i in np.flatnonzero(np.abs(pred) > c):
        if g[i] <= busy:
            continue
        e = g[i] + LATENCY
        moves.append(
            np.sign(pred[i]) * (at(t, mid, np.array([e + h * SEC]))[0] - at(t, mid, np.array([e]))[0])
        )
        busy = e + h * SEC
    m = np.asarray(moves)
    sd = float(m.std(ddof=1)) if len(m) > 1 else 0.0
    return {
        "signals": len(m),
        "mean_gross_usd_per_oz": float(m.mean()) if len(m) else 0.0,
        "t_stat": float(m.mean() / (sd / math.sqrt(len(m)))) if sd > 0 else 0.0,
    }


def main() -> int:
    ticks, _ = read_mt5_dir(Path(sys.argv[1]))
    t, mid = ticks.t_ns, (ticks.bid + ticks.ask) / 2
    top = read_bybit(Path(sys.argv[2]))
    tb = top["ts_ms"] * 1_000_000
    start = max(int(t[0]), int(tb[0])) + 3_600 * SEC + 10 * SEC
    g = np.arange(start - start % STEP, min(int(t[-1]), int(tb[-1]), END) - 70 * SEC, STEP, dtype="int64")
    g = g[(g - at(t, t, g) < 5 * SEC) & (g - at(tb, tb, g) < 60 * SEC)]
    is_ = g < SPLIT
    spread = at(t, ticks.ask, g[~is_]) - at(t, ticks.bid, g[~is_])
    out: dict[str, object] = {
        "hypothesis": "H-XAU_SIGNAL_VS_COST",
        "dukascopy_spread_usd_oos": {
            "median": float(np.median(spread)),
            "p25": float(np.percentile(spread, 25)),
        },
        "results": {},
    }
    y = at(t, mid, g + 10 * SEC) - at(t, mid, g)
    for name, shift in (("rule", 0), ("placebo_bybit_1h_old", 3_600 * SEC)):
        x = features(g, top, t, mid, shift)
        beta, *_ = np.linalg.lstsq(x[is_], y[is_], rcond=None)
        pred = x[~is_] @ beta
        out["results"][name] = {
            f"{c:.2f}": {f"{h}s": gross(g[~is_], pred, t, mid, c, h) for h in HOLDS_S} for c in THRESHOLDS
        }
    (ROOT / "research/experiments/xau_signal_vs_cost.json").write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps(out["dukascopy_spread_usd_oos"]))
    for name, res in out["results"].items():
        for c, row in res.items():
            print(
                name,
                c,
                {
                    h: (r["signals"], round(r["mean_gross_usd_per_oz"], 3), round(r["t_stat"], 1))
                    for h, r in row.items()
                },
            )
    return 0


if __name__ == "__main__":
    sys.exit(main())
