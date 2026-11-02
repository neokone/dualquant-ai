"""Replay H-BINANCE_SMALLCAP_TAKER_3S on the 1-second grid of ``convert_binance_um_1s.py``.

Linear 3-second forecast of the mid from the level-1 book and the trade flow of the last seconds,
fitted on 2023-12-01 -> 2024-01-31 and judged on 2024-02-01 -> 2024-03-30 per asset. Taker rule:
trade when |forecast| exceeds the relative spread plus the 0.10 % round-trip fee, enter at the
quote 20 ms after the decision, exit at the quote 3 s later (20 ms after the exit decision).
Also reported, outside the verdict: the same rule without fees (what the article's gross numbers
measure) and the out-of-sample R2. Placebo: features one hour old (no wrap-around). Baseline: past mid returns only.

Run: poetry run python -I scripts/run_binance_smallcap_taker.py
"""

from __future__ import annotations

import json
import math
import sys
from datetime import UTC, date, datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ("ETCUSDT", "ENJUSDT", "ROSEUSDT")
DEV = (date(2023, 12, 1), date(2024, 1, 31))
TEST = (date(2024, 2, 1), date(2024, 3, 30))  # last bookTicker archive: 2024-03-30
FEE_RT = 0.0010  # 0.05 % per side, USDⓈ-M VIP 0 without BNB
HOLD = 3  # seconds
PLACEBO = 3_600  # rows of one second


def load(symbol: str) -> dict[str, np.ndarray]:
    d = ROOT / "data/external/binance_um" / symbol
    days = []
    x = DEV[0]
    while x <= TEST[1]:
        days.append(x)
        x = date.fromordinal(x.toordinal() + 1)
    missing = [x for x in days if not (d / f"{x.isoformat()}.npz").exists()]
    if missing:
        raise SystemExit(f"{symbol}: days missing, refusing to replay: {missing[:5]}...")
    parts = [dict(np.load(d / f"{x.isoformat()}.npz")) for x in days]
    return {k: np.concatenate([p[k] for p in parts]) for k in parts[0]}


def lagged_sum(a: np.ndarray, n: int) -> np.ndarray:
    c = np.concatenate([[0.0], np.cumsum(a)])
    out = c[n:] - c[:-n]
    return np.concatenate([np.full(n - 1, np.nan), out])


def ret(mid: np.ndarray, n: int) -> np.ndarray:
    out = np.full(len(mid), np.nan)
    out[n:] = mid[n:] / mid[:-n] - 1
    return out


def features(z: dict[str, np.ndarray]) -> np.ndarray:
    mid = (z["bid"] + z["ask"]) / 2
    net_val = z["buy_val"] - z["sell_val"]
    vol = z["buy_vol"] + z["sell_vol"]
    with np.errstate(invalid="ignore", divide="ignore"):
        buy_dev = np.where(z["buy_vol"] > 0, z["buy_val"] / z["buy_vol"] / mid - 1, 0.0)
        sell_dev = np.where(z["sell_vol"] > 0, z["sell_val"] / z["sell_vol"] / mid - 1, 0.0)
        imb = (z["bid_qty"] - z["ask_qty"]) / (z["bid_qty"] + z["ask_qty"])
        net_share = np.where(vol > 0, (z["buy_vol"] - z["sell_vol"]) / vol, 0.0)
    return np.column_stack(
        [
            np.ones(len(mid)),
            (z["ask"] - z["bid"]) / mid,
            imb,
            net_val,
            lagged_sum(net_val, 5),
            net_share,
            z["n_signed"],
            lagged_sum(z["n_signed"], 5),
            buy_dev,
            sell_dev,
            ret(mid, 1),
            ret(mid, 3),
            ret(mid, 10),
        ]
    )


def trades(
    pred: np.ndarray, z: dict[str, np.ndarray], idx: np.ndarray, fee: float
) -> list[tuple[int, float]]:
    mid = (z["bid"] + z["ask"]) / 2
    spread = (z["ask"] - z["bid"]) / mid
    out: list[tuple[int, float]] = []
    busy = -1
    for j in np.flatnonzero(np.abs(pred) > spread[idx] + fee):
        i = idx[j]
        if z["t_ms"][i] <= busy:
            continue
        side = 1 if pred[j] > 0 else -1
        entry = z["entry_ask"][i] if side > 0 else z["entry_bid"][i]
        exit_ = z["exit_bid"][i] if side > 0 else z["exit_ask"][i]
        out.append((int(z["t_ms"][i]), float(side * (exit_ - entry) / entry - fee)))
        busy = int(z["t_ms"][i]) + HOLD * 1_000
    return out


def summary(tr: list[tuple[int, float]]) -> dict[str, object]:
    pnl = np.array([p for _, p in tr]) * 1e4  # basis points
    weeks: dict[str, float] = {}
    for t, p in tr:
        iso = datetime.fromtimestamp(t / 1e3, UTC).isocalendar()
        key = f"{iso.year}-W{iso.week:02d}"
        weeks[key] = weeks.get(key, 0.0) + p * 1e4
    sd = float(pnl.std(ddof=1)) if len(pnl) > 1 else 0.0
    return {
        "trades": len(pnl),
        "total_bp": round(float(pnl.sum()), 2),
        "mean_bp": round(float(pnl.mean()), 3) if len(pnl) else 0.0,
        "t_stat": round(float(pnl.mean() / (sd / math.sqrt(len(pnl)))), 2) if sd > 0 else 0.0,
        "positive_weeks": sum(v > 0 for v in weeks.values()),
        "weeks": len(weeks),
    }


def day_ms(d: date) -> int:
    return (d.toordinal() - date(1970, 1, 1).toordinal()) * 86_400_000


def main() -> int:
    result: dict[str, object] = {
        "hypothesis": "H-BINANCE_SMALLCAP_TAKER_3S",
        "dev": str(DEV),
        "test": str(TEST),
    }
    passed = []
    for sym in ASSETS:
        z = load(sym)
        mid = (z["bid"] + z["ask"]) / 2
        y = ((z["exit_bid"] + z["exit_ask"]) / 2) / mid - 1
        x = features(z)
        is_dev = z["t_ms"] < day_ms(TEST[0])
        runs = {}
        for name, cols, shift in (
            ("rule", slice(None), 0),
            ("placebo_1h_old", slice(None), PLACEBO),
            ("past_returns_only", [0, 10, 11, 12], 0),
        ):
            xs = x[:, cols]
            if shift:  # features one hour old; the first hour has none (no wrap-around)
                xs = np.concatenate([np.full((shift, xs.shape[1]), np.nan), xs[:-shift]])
            # rows usable by this run: every feature and the target finite
            good = np.isfinite(xs).all(axis=1) & np.isfinite(y)
            dev, test = np.flatnonzero(good & is_dev), np.flatnonzero(good & ~is_dev)
            beta, *_ = np.linalg.lstsq(xs[dev], y[dev], rcond=None)
            pred = xs[test] @ beta
            r2 = 1 - np.var(y[test] - pred) / np.var(y[test])
            runs[name] = {
                "oos_r2": round(float(r2), 5),
                "mean_abs_forecast_bp": round(float(np.mean(np.abs(pred)) * 1e4), 3),
                "net": summary(trades(pred, z, test, FEE_RT)),
                "no_fee_reported_only": summary(trades(pred, z, test, 0.0)),
            }
        spread_bp = float(np.median((z["ask"] - z["bid"])[test] / mid[test]) * 1e4)
        abs_move_bp = float(np.mean(np.abs(y[test])) * 1e4)
        rule, plc = runs["rule"]["net"], runs["placebo_1h_old"]["net"]
        if rule["t_stat"] >= 2 and rule["positive_weeks"] >= 6 and rule["total_bp"] > plc["total_bp"]:
            passed.append(sym)
        result[sym] = {
            "median_spread_bp": round(spread_bp, 3),
            "mean_abs_3s_move_bp": round(abs_move_bp, 3),
            **runs,
        }
        print(sym, json.dumps(result[sym]), flush=True)
    nets = [result[s]["rule"]["net"]["total_bp"] for s in ASSETS]
    plcs = [result[s]["placebo_1h_old"]["net"]["total_bp"] for s in ASSETS]
    if all(n <= 0 for n in nets) or all(n <= p for n, p in zip(nets, plcs, strict=True)):
        verdict = "REJECTED"
    elif passed:
        verdict = "PROMISING"
    else:
        verdict = "INSUFFICIENT_EVIDENCE"
    result["verdict"] = verdict
    out = ROOT / "research/experiments/binance_smallcap_taker_3s.json"
    out.write_text(json.dumps(result, indent=1) + "\n")
    print("verdict", verdict)
    return 0


if __name__ == "__main__":
    sys.exit(main())
