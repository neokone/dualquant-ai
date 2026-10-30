"""Replay H-XAU_BITGET_FLOW_LEAD: Bitget XAUUSDT trade flow and VPIN against Dukascopy XAUUSD.

Signals use Bitget trades dated by Bitget's clock plus 150 ms (Tokyo to Europe); orders are
taker orders at Dukascopy, filled at the quote in force 100 ms after the decision, held H
seconds, commission 0.20 USD/oz per side. The regression is fitted on 2026-08-24 -> 2026-09-20
and judged on 2026-09-21 -> 2026-10-23 only.

Run: python scripts/run_xau_bitget_flow.py <Dukascopy MT5 export dir> <Bitget trades dir>
"""

from __future__ import annotations

import gzip
import json
import math
import sys
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dualquant.data.xau_ticks import read_mt5_dir  # noqa: E402
from dualquant.research.microstructure import vpin  # noqa: E402

SEC = 1_000_000_000
STEP = SEC // 4
DELAY = 150_000_000  # Bitget trade seen in Europe
LATENCY = 100_000_000  # decision to fill at Dukascopy
COMMISSION_RT = 0.40  # USD/oz, measured by the demo probe
SPLIT = int(datetime(2026, 9, 21, tzinfo=UTC).timestamp()) * SEC
END = int(datetime(2026, 10, 24, tzinfo=UTC).timestamp()) * SEC
HORIZONS_S = (1, 5, 10)


def read_bitget(directory: Path) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    t, size, buy = [], [], []
    for path in sorted(directory.glob("XAUUSDT_*.csv.gz")):
        with gzip.open(path, "rt") as f:
            next(f)
            for line in f:
                ts, _, _, sz, side = line.rstrip("\n").split(",")
                t.append(int(ts) * 1_000_000)
                size.append(float(sz))
                buy.append(side == "buy")
    order = np.argsort(np.asarray(t), kind="stable")
    return np.asarray(t)[order], np.asarray(size)[order], np.asarray(buy)[order]


def at(times: np.ndarray, values: np.ndarray, x: np.ndarray) -> np.ndarray:
    """Value in force at each x (last value with time <= x); values[0] before the first."""
    return values[np.maximum(np.searchsorted(times, x, side="right") - 1, 0)]


def features(
    g: np.ndarray,
    tb: np.ndarray,
    sz: np.ndarray,
    buy: np.ndarray,
    t: np.ndarray,
    mid: np.ndarray,
    bucket: float,
) -> np.ndarray:
    seen = tb + DELAY
    cum = np.concatenate([[0.0], np.cumsum(np.where(buy, sz, -sz))])
    signed = lambda x: cum[np.searchsorted(seen, x, side="right")]  # noqa: E731
    vt, vv = vpin(seen, sz, buy, bucket, window=50)
    v = at(vt, vv, g) if len(vt) else np.zeros(len(g))
    m = lambda x: at(t, mid, x)  # noqa: E731
    return np.column_stack(
        [
            np.ones(len(g)),
            signed(g) - signed(g - SEC),
            signed(g) - signed(g - 5 * SEC),
            v,
            m(g) - m(g - SEC),
            m(g) - m(g - 5 * SEC),
        ]
    )


def trade(
    g: np.ndarray, pred: np.ndarray, t: np.ndarray, bid: np.ndarray, ask: np.ndarray, h: int
) -> list[tuple[int, float]]:
    spread = at(t, ask, g) - at(t, bid, g)
    cand = np.flatnonzero(np.abs(pred) > spread + COMMISSION_RT)
    out: list[tuple[int, float]] = []
    busy = -1
    for i in cand:
        if g[i] <= busy:
            continue
        side = 1 if pred[i] > 0 else -1
        e, x = g[i] + LATENCY, g[i] + LATENCY + h * SEC
        j, k = np.searchsorted(t, [e, x], side="right") - 1
        if x - t[k] > 60 * SEC:  # exit falls in a quote gap
            continue
        entry = ask[j] if side > 0 else bid[j]
        exit_ = bid[k] if side > 0 else ask[k]
        out.append((int(g[i]), float(side * (exit_ - entry) - COMMISSION_RT)))
        busy = x
    return out


def summary(trades: list[tuple[int, float]]) -> dict[str, object]:
    pnl = np.array([p for _, p in trades])
    weeks: dict[str, float] = {}
    for ts, p in trades:
        d = datetime.fromtimestamp(ts / SEC, UTC).isocalendar()
        key = f"{d.year}-W{d.week:02d}"
        weeks[key] = weeks.get(key, 0.0) + p
    sd = float(pnl.std(ddof=1)) if len(pnl) > 1 else 0.0
    return {
        "trades": len(pnl),
        "total_net_usd_per_oz": float(pnl.sum()),
        "mean_net_usd_per_oz": float(pnl.mean()) if len(pnl) else 0.0,
        "t_stat": float(pnl.mean() / (sd / math.sqrt(len(pnl)))) if sd > 0 else 0.0,
        "weeks": dict(sorted(weeks.items())),
        "positive_weeks": sum(v > 0 for v in weeks.values()),
    }


def main() -> int:
    ticks, manifest = read_mt5_dir(Path(sys.argv[1]))
    t, bid, ask = ticks.t_ns, ticks.bid, ticks.ask
    mid = (bid + ask) / 2
    tb, sz, buy = read_bitget(Path(sys.argv[2]))
    start = max(int(t[0]), int(tb[0])) + 10 * SEC
    g = np.arange(start - start % STEP, min(int(t[-1]), int(tb[-1]), END) - 15 * SEC, STEP, dtype="int64")
    quoted = (g - at(t, t, g) < 5 * SEC) & (g - at(tb, tb, g) < 60 * SEC)
    g = g[quoted]
    is_ = g < SPLIT
    day_vol = {}
    for d in np.unique(tb[tb < SPLIT] // (86_400 * SEC)):
        day_vol[int(d)] = float(sz[(tb // (86_400 * SEC)) == d].sum())
    bucket = float(np.median(list(day_vol.values()))) / 50
    lag_corr = {}
    r_d = at(t, mid, g + SEC) - at(t, mid, g)
    runs = []
    for name, shift in (("rule", 0), ("placebo_bitget_1h_old", 3_600 * SEC)):
        x = features(g, tb + shift, sz, buy, t, mid, bucket)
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
                f1 = features(g + lag_ms * 1_000_000, tb, sz, buy, t, mid, bucket)[:, 1]
                lag_corr[lag_ms] = float(np.corrcoef(f1[is_], r_d[is_])[0, 1])
    own = features(g, tb, sz, buy, t, mid, bucket)[:, [0, 4, 5]]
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
        if r["signals"] == "placebo_bitget_1h_old"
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
        "hypothesis": "H-XAU_BITGET_FLOW_LEAD",
        "source": f"MT5 export {manifest['company']} {manifest['symbol']} + Bitget XAUUSDT fills-history",
        "dukascopy_ticks": len(t),
        "bitget_trades": len(tb),
        "grid_points": {"in_sample": int(is_.sum()), "out_of_sample": int((~is_).sum())},
        "vpin_bucket_oz": bucket,
        "corr_bitget_flow_1s_vs_next_1s_dukascopy_move_by_lag_ms": lag_corr,
        "verdict": verdict,
        "runs": runs,
    }
    (ROOT / "research/experiments/xau_bitget_flow_lead.json").write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps({k: v for k, v in out.items() if k != "runs"}, indent=1))
    for r in runs:
        print(
            r["signals"],
            r["horizon_s"],
            r.get("oos_r2"),
            {k: r["oos"][k] for k in ("trades", "total_net_usd_per_oz", "t_stat", "positive_weeks")},
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
