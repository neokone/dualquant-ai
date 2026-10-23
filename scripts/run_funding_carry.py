"""H-FUNDING_CARRY: long MEXC spot, short MEXC perpetual, same notional, on the funding rule
pre-registered in research/hypotheses/H-FUNDING_CARRY.yaml.

At each settlement the mean of the last 21 observed rates is known; the position opens when it
exceeds the round-trip cost / 21 and closes when it falls below 0. Orders execute at the close
of the hour that starts at the triggering settlement (both legs at their own close), so a
decision never uses a later price. A held position receives each later settlement's rate times
the perpetual notional at that time. Fees and a slippage per leg and side are charged at entry
and exit; the basis (spot minus perpetual) change is the residual price PnL.

Capital per asset: 1 USD of spot plus 0.5 USD of perpetual margin (2x), committed for the whole
period even when flat. Margin risk: the largest perpetual high above its entry price during each
hold (a 2x short is called near +50 %).

Run: poetry run python -I scripts/run_funding_carry.py
Output: research/experiments/funding_carry_results.json
"""

from __future__ import annotations

import hashlib
import json
import math
import sys
import warnings
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dualquant.data.snapshots import read_snapshot  # noqa: E402
from dualquant.research.registry import TrialRegistry, load_hypotheses  # noqa: E402

# raised inside pandas' own Timedelta construction with this numpy, not by this script
warnings.filterwarnings(
    "ignore", message="The 'generic' unit for NumPy timedelta", category=DeprecationWarning
)

RAW = ROOT / "data/raw/mexc"
BASES = ("BTC", "ETH", "SOL", "XRP", "DOGE", "AVAX", "NEAR", "AAVE", "ZEC")
LOOKBACK = 21
SCENARIOS = {  # per leg and side: (spot fee, perpetual fee, slippage)
    "maker": (0.0, 0.0001, 0.0001),
    "taker": (0.0005, 0.0004, 0.0002),
}
CAPITAL = 1.5  # USD per asset: 1 spot + 0.5 margin
LIQUIDATION_RISE = 0.5  # a 2x short loses its whole margin at +50 % (earlier with maintenance margin)
HOUR = pd.Timedelta(hours=1)


def latest(pattern: str) -> Path:
    files = sorted(RAW.glob(pattern), key=lambda p: p.name.split("_")[-1])
    if not files:
        raise SystemExit(f"missing {pattern}")
    return files[-1]


def load(base: str) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, list[Path]]:
    paths = [
        latest(f"{base}_USDT_funding_*.manifest.json"),
        latest(f"{base}_USDT_Min60_*.manifest.json"),
        latest(f"{base}_USDT_SPOT_Min60_*.manifest.json"),
    ]
    funding, perp, spot = (read_snapshot(p) for p in paths)
    return funding, perp, spot, paths


def simulate(base: str, scenario: str) -> dict[str, Any]:  # noqa: PLR0915 (one event loop)
    funding, perp, spot, _ = load(base)
    fee_s, fee_p, slip = SCENARIOS[scenario]
    round_trip = 2 * (fee_s + fee_p + 2 * slip)  # both legs, entry and exit
    threshold = round_trip / LOOKBACK
    rates = funding["funding_rate"]
    avg = rates.rolling(LOOKBACK).mean()
    end = min(perp.index[-1], spot.index[-1], rates.index[-1])
    hours = pd.date_range(rates.index[LOOKBACK - 1], end, freq="1h", tz="UTC")
    bars = pd.date_range(hours[0] - HOUR, end, freq="1h", tz="UTC")
    # a missing bar keeps the last close (no funding or decision is dropped); counted and reported
    filled = {k: (perp[k].reindex(bars), spot[k].reindex(bars)) for k in ("close", "high")}
    missing_bars = {
        "perp": int(filled["close"][0].isna().sum()),
        "spot": int(filled["close"][1].isna().sum()),
    }
    perp_close, spot_close = filled["close"][0].ffill(), filled["close"][1].ffill()
    perp_high = filled["high"][0].fillna(perp_close)
    if perp_close.isna().any() or spot_close.isna().any():
        raise SystemExit(f"{base}: no price at the start of the period")
    pnl = np.zeros(len(hours))  # realised + mark-to-market change, per hour
    holds: list[dict[str, Any]] = []
    pos: dict[str, Any] | None = None
    funding_sum = basis_sum = fees_sum = 0.0

    def mark(t: pd.Timestamp) -> float:
        return pos["qs"] * spot_close[t] - pos["qp"] * perp_close[t] if pos else 0.0

    settle = set(rates.index)
    last_value = 0.0
    for i, t in enumerate(hours):
        bar_close_t = t - HOUR  # the bar that closes at t opened one hour earlier
        change = 0.0
        if pos is not None:
            value = mark(bar_close_t)
            change += value - last_value
            last_value = value
            if t in settle and t > pos["entry_time"]:
                cash = float(rates[t]) * pos["qp"] * float(perp_close[bar_close_t])
                pos["funding"] += cash
                funding_sum += cash
                change += cash
            pos["max_rise"] = max(pos["max_rise"], float(perp_high[bar_close_t]) / pos["perp_entry"] - 1)
        # decisions at a settlement, executed at the close of the hour that starts there
        if t - HOUR in settle and not math.isnan(avg.get(t - HOUR, math.nan)):
            a = float(avg[t - HOUR])
            px_s, px_p = float(spot_close[bar_close_t]), float(perp_close[bar_close_t])
            if pos is None and a > threshold:
                cost = 1.0 * (fee_s + slip) + 1.0 * (fee_p + slip)
                pos = {
                    "qs": 1.0 / px_s,
                    "qp": 1.0 / px_p,
                    "entry_time": t,
                    "perp_entry": px_p,
                    "funding": 0.0,
                    "max_rise": 0.0,
                    "basis_entry": px_s - px_p,
                    "fees": cost,
                }
                last_value = mark(bar_close_t)
                change -= cost
                fees_sum += cost
            elif pos is not None and a < 0:
                cost = pos["qs"] * px_s * (fee_s + slip) + pos["qp"] * px_p * (fee_p + slip)
                change -= cost
                fees_sum += cost
                price_pnl = mark(bar_close_t)  # both legs opened at 1 USD: the entry mark is 0
                basis_sum += price_pnl
                holds.append(
                    {
                        "entry": pos["entry_time"].isoformat(),
                        "exit": t.isoformat(),
                        "days": round((t - pos["entry_time"]) / pd.Timedelta(days=1), 2),
                        "funding": round(pos["funding"], 6),
                        "price_pnl": round(price_pnl, 6),
                        "fees": round(pos["fees"] + cost, 6),
                        "max_perp_rise": round(pos["max_rise"], 4),
                    }
                )
                pos, last_value = None, 0.0
        pnl[i] = change
    if pos is not None:  # still open at the end: marked, exit costs charged
        t = hours[-1]
        px_s, px_p = float(spot_close[t - HOUR]), float(perp_close[t - HOUR])
        cost = pos["qs"] * px_s * (fee_s + slip) + pos["qp"] * px_p * (fee_p + slip)
        pnl[-1] -= cost
        fees_sum += cost
        basis_sum += mark(t - HOUR)
        holds.append({"entry": pos["entry_time"].isoformat(), "exit": "open", "funding": round(pos["funding"], 6),
                      "days": round((t - pos["entry_time"]) / pd.Timedelta(days=1), 2),
                      "max_perp_rise": round(pos["max_rise"], 4)})  # fmt: skip
    pnl_hour = pd.Series(pnl, index=hours)
    daily = pnl_hour.resample("1D").sum()
    years = (hours[-1] - hours[0]) / pd.Timedelta(days=365.25)
    net = float(pnl_hour.sum())
    sd = float(daily.std())
    days_in = sum(h.get("days", 0) or 0 for h in holds)
    return {
        "net_usd_per_asset": round(net, 6),
        "funding_usd": round(funding_sum, 6),
        "price_pnl_usd": round(basis_sum, 6),
        "fees_usd": round(fees_sum, 6),
        "annual_return_on_capital": round(net / CAPITAL / years, 4),
        "daily_sharpe_annualised": round(float(daily.mean()) / sd * math.sqrt(365), 2) if sd > 0 else 0.0,
        "holds": len(holds),
        "days_in_position": round(days_in, 1),
        "max_perp_rise": max((h["max_perp_rise"] for h in holds), default=0.0),
        "missing_bars": missing_bars,
        "daily": daily,
        "hold_list": holds,
    }


def main() -> int:
    hyps = load_hypotheses(ROOT / "research/hypotheses")
    registry = TrialRegistry(ROOT / "research/experiments/microstructure.jsonl", hyps)
    inputs = sorted(hashlib.sha256(p.read_bytes()).hexdigest() for b in BASES for p in load(b)[3])
    body = ["H-FUNDING_CARRY", LOOKBACK, SCENARIOS, CAPITAL, list(BASES), inputs]
    plan = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
    if plan not in {r.plan_digest for r in registry.reservations()}:
        registry.reserve("H-FUNDING_CARRY", plan, len(BASES), "single pre-registered carry rule x 9 assets")
    result: dict[str, Any] = {"hypothesis": "H-FUNDING_CARRY", "plan": plan}
    for scenario in SCENARIOS:
        per: dict[str, dict[str, Any]] = {}
        daily: list[pd.Series] = []
        for base in BASES:
            r = simulate(base, scenario)
            daily.append(r.pop("daily").rename(base))
            per[base] = r
            print(scenario, base, {k: v for k, v in r.items() if k != "hold_list"}, flush=True)
        port = pd.concat(daily, axis=1).fillna(0.0).sum(axis=1)
        years = (port.index[-1] - port.index[0]) / pd.Timedelta(days=365.25)
        cum = port.cumsum()
        half = len(port) // 2
        portfolio = {
            "net_usd": round(float(port.sum()), 6),
            "capital_usd": CAPITAL * len(BASES),
            "annual_return_on_capital": round(float(port.sum()) / (CAPITAL * len(BASES)) / years, 4),
            "daily_sharpe_annualised": round(float(port.mean()) / sd * math.sqrt(365), 2)
            if (sd := float(port.std())) > 0
            else 0.0,
            "assets_with_2x_short_liquidated": sorted(
                b for b, r in per.items() if r["max_perp_rise"] >= LIQUIDATION_RISE
            ),
            "max_drawdown_usd": round(float((cum.cummax() - cum).max()), 6),
            "first_half_net_usd": round(float(port.iloc[:half].sum()), 6),
            "second_half_net_usd": round(float(port.iloc[half:].sum()), 6),
            "days": len(port),
            "from": port.index[0].isoformat(),
            "to": port.index[-1].isoformat(),
        }
        print(scenario, "portfolio", portfolio, flush=True)
        result[scenario] = {"portfolio": portfolio, "assets": per}
    out = ROOT / "research/experiments/funding_carry_results.json"
    out.write_text(json.dumps(result, indent=1, default=float) + "\n", encoding="utf-8")
    print("written", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
