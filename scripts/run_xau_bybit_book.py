"""Replay H-XAU_BYBIT_BOOK_LEAD: Bybit XAUUSDT book signals (OBI, micro-price, OFI) against Dukascopy.

Same protocol as ``run_xau_bitget_flow.py`` (signals at Bybit time + 150 ms, 250 ms grid, taker
fill at Dukascopy 100 ms after the decision, 0.40 USD/oz round-trip commission, fit before
2026-09-21, judge after), with the order book formulas of the document computed from Bybit's
best quotes and their sizes.

Run: python scripts/run_xau_bybit_book.py <Dukascopy MT5 export dir> <Bybit top dir>
"""

from __future__ import annotations

import json
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from run_xau_bitget_flow import DELAY, END, HORIZONS_S, SEC, SPLIT, STEP, at, summary, trade  # noqa: E402

from dualquant.data.xau_ticks import read_mt5_dir  # noqa: E402


def read_bybit(directory: Path) -> np.ndarray:
    paths = sorted(directory.glob("XAUUSDT_*.npz"))
    days = [date.fromisoformat(f"{p.stem[8:12]}-{p.stem[12:14]}-{p.stem[14:16]}") for p in paths]
    missing = [d for d in (days[0] + timedelta(n) for n in range((days[-1] - days[0]).days)) if d not in days]
    if missing:
        raise SystemExit(f"Bybit days missing, refusing to replay: {missing}")
    parts = [np.load(p)["top"] for p in paths]
    top = np.concatenate(parts)
    return top[np.argsort(top["ts_ms"], kind="stable")]


def features(g: np.ndarray, top: np.ndarray, t: np.ndarray, mid: np.ndarray, shift: int) -> np.ndarray:
    seen = top["ts_ms"] * 1_000_000 + DELAY + shift
    b, a, bq, aq = top["bid"], top["ask"], top["bid_qty"], top["ask_qty"]
    e = np.zeros(len(top))
    e[1:] = (
        bq[1:] * (b[1:] >= b[:-1])
        - bq[:-1] * (b[1:] <= b[:-1])
        - aq[1:] * (a[1:] <= a[:-1])
        + aq[:-1] * (a[1:] >= a[:-1])
    )
    cum = np.cumsum(e)
    bmid = (b + a) / 2
    obi = (bq - aq) / (bq + aq)
    micro = (b * aq + a * bq) / (bq + aq) - bmid
    v = lambda arr, x: at(seen, arr, x)  # noqa: E731
    m = lambda x: at(t, mid, x)  # noqa: E731
    return np.column_stack(
        [
            np.ones(len(g)),
            v(obi, g),
            v(micro, g),
            v(cum, g) - v(cum, g - SEC),
            v(cum, g) - v(cum, g - 5 * SEC),
            v(bmid, g) - v(bmid, g - SEC),
            v(bmid, g) - v(bmid, g - 5 * SEC),
            m(g) - m(g - SEC),
            m(g) - m(g - 5 * SEC),
        ]
    )


def main() -> int:
    ticks, manifest = read_mt5_dir(Path(sys.argv[1]))
    t, bid, ask = ticks.t_ns, ticks.bid, ticks.ask
    mid = (bid + ask) / 2
    top = read_bybit(Path(sys.argv[2]))
    tb = top["ts_ms"] * 1_000_000
    if tb[0] > t[0] or tb[-1] < t[-1]:
        raise SystemExit("Bybit book does not cover the Dukascopy ticks, refusing to replay")
    start = max(int(t[0]), int(tb[0])) + 3_600 * SEC + 10 * SEC  # room for the 1 h placebo
    g = np.arange(start - start % STEP, min(int(t[-1]), int(tb[-1]), END) - 15 * SEC, STEP, dtype="int64")
    g = g[(g - at(t, t, g) < 5 * SEC) & (g - at(tb, tb, g) < 60 * SEC)]
    is_ = g < SPLIT
    runs = []
    lag_corr = {}
    r_d = at(t, mid, g + SEC) - at(t, mid, g)
    for name, shift in (("rule", 0), ("placebo_bybit_1h_old", 3_600 * SEC)):
        x = features(g, top, t, mid, shift)
        for h in HORIZONS_S:
            y = at(t, mid, g + h * SEC) - at(t, mid, g)
            beta, *_ = np.linalg.lstsq(x[is_], y[is_], rcond=None)
            pred = x[~is_] @ beta
            runs.append(
                {
                    "signals": name,
                    "horizon_s": h,
                    "beta": beta.tolist(),
                    "oos_r2": float(1 - np.var(y[~is_] - pred) / np.var(y[~is_])),
                    "oos": summary(trade(g[~is_], pred, t, bid, ask, h)),
                }
            )
        if shift == 0:
            for lag_ms in (-1000, -500, -250, 0, 250, 500, 1000):
                f = features(g + lag_ms * 1_000_000, top, t, mid, 0)[:, 5]
                lag_corr[lag_ms] = float(np.corrcoef(f[is_], r_d[is_])[0, 1])
    own = features(g, top, t, mid, 0)[:, [0, 7, 8]]
    for h in HORIZONS_S:
        y = at(t, mid, g + h * SEC) - at(t, mid, g)
        beta, *_ = np.linalg.lstsq(own[is_], y[is_], rcond=None)
        runs.append(
            {
                "signals": "dukascopy_past_only",
                "horizon_s": h,
                "beta": beta.tolist(),
                "oos": summary(trade(g[~is_], own[~is_] @ beta, t, bid, ask, h)),
            }
        )
    rule = [r for r in runs if r["signals"] == "rule"]
    placebo = {
        r["horizon_s"]: r["oos"]["total_net_usd_per_oz"]
        for r in runs
        if r["signals"] == "placebo_bybit_1h_old"
    }
    if all(r["oos"]["total_net_usd_per_oz"] <= 0 for r in rule) or all(
        r["oos"]["total_net_usd_per_oz"] <= placebo[r["horizon_s"]] for r in rule
    ):
        verdict = "REJECTED"
    elif any(r["oos"]["t_stat"] >= 2 and r["oos"]["positive_weeks"] >= 3 for r in rule):
        verdict = "PROMISING"
    else:
        verdict = "INSUFFICIENT_EVIDENCE"
    out = {
        "hypothesis": "H-XAU_BYBIT_BOOK_LEAD",
        "source": f"MT5 export {manifest['company']} {manifest['symbol']} + Bybit XAUUSDT ob200 public archive",
        "dukascopy_ticks": len(t),
        "bybit_best_quote_changes": len(top),
        "grid_points": {"in_sample": int(is_.sum()), "out_of_sample": int((~is_).sum())},
        "corr_bybit_mid_move_1s_vs_next_1s_dukascopy_move_by_lag_ms": lag_corr,
        "verdict": verdict,
        "runs": runs,
    }
    (ROOT / "research/experiments/xau_bybit_book_lead.json").write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps({k: v for k, v in out.items() if k != "runs"}, indent=1))
    for r in runs:
        keys = ("trades", "total_net_usd_per_oz", "mean_net_usd_per_oz", "t_stat", "positive_weeks")
        print(r["signals"], r["horizon_s"], r.get("oos_r2"), {k: r["oos"][k] for k in keys})
    return 0


if __name__ == "__main__":
    sys.exit(main())
