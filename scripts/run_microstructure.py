"""Microstructure study on Tardis tick data (H-OFI_TAKER, H-XVENUE_ARB).

Development days 2026-07-01 and 2026-08-01 choose every parameter; test days 2026-09-01 and
2026-10-01 are only evaluated, once, with the chosen parameters. Trials are reserved in the
registry before any test result exists.

Usage: poetry run python -I scripts/run_microstructure.py [--registry research/experiments/microstructure.jsonl]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from itertools import product
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dualquant.data.tardis import verify_manifest  # noqa: E402
from dualquant.research import microstructure as ms  # noqa: E402
from dualquant.research.registry import TrialRegistry, load_hypotheses  # noqa: E402

DATA = ROOT / "data/external/tardis"
DEV = ("2026-07-01", "2026-08-01")
TEST = ("2026-09-01", "2026-10-01")
VENUES = {  # exchange: {asset: (symbol, units of base per quoted amount)}
    "mexc-futures": {"BTC": ("BTC_USDT", 0.0001), "ETH": ("ETH_USDT", 0.01)},
    "okex-swap": {"BTC": ("BTC-USDT-SWAP", 0.01), "ETH": ("ETH-USDT-SWAP", 0.1)},
    "bitget-futures": {"BTC": ("BTCUSDT", 1.0), "ETH": ("ETHUSDT", 1.0)},
}
TAKER_FEE_BPS = {"mexc-futures": 4.0, "okex-swap": 5.0, "bitget-futures": 6.0}  # public base tiers
OFI_GRID = list(product((1, 5, 30), (1, 3), (0.0, 2.0, 5.0, 10.0)))  # interval s, horizon x, threshold
LEAD_GRID = list(product(("okex-swap", "bitget-futures"), (2.0, 5.0, 10.0, 20.0), (1, 5)))


def quotes(exchange: str, asset: str, day: str, clock: str = "timestamp") -> ms.Quotes:
    sym = VENUES[exchange][asset][0]
    return ms.load_quotes(DATA / exchange / "quotes" / day / f"{sym}.csv.gz", clock)


def venue_stats() -> list[dict[str, Any]]:
    rows = []
    for exchange, assets in VENUES.items():
        for asset, (_sym, unit) in assets.items():
            for day in DEV + TEST:
                q = quotes(exchange, asset, day)
                depth_usd = (q.bq + q.aq) / 2 * unit * q.mid
                rows.append(
                    {
                        "venue": exchange,
                        "asset": asset,
                        "day": day,
                        "updates": len(q.t),
                        "dropped": q.dropped,
                        "median_spread_bps": round(float(np.median((q.ask - q.bid) / q.mid * 1e4)), 4),
                        "median_top_depth_usd": round(float(np.median(depth_usd)), 0),
                    }
                )
    return rows


def ofi_regressions(exchange: str, asset: str) -> list[dict[str, Any]]:
    """Contemporaneous (replication of Cont et al.) and predictive R², dev fit frozen on test."""
    out = []
    for interval in (1, 10, 60):
        fits = {}
        for split, days in (("dev", DEV), ("test", TEST)):
            xs, rc, rn = [], [], []
            for day in days:
                g = ms.grid(quotes(exchange, asset, day), interval)
                c, n = ms.returns_bps(g)
                xs.append(g.ofi)
                rc.append(c)
                rn.append(n)
            fits[split] = (np.concatenate(xs), np.concatenate(rc), np.concatenate(rn))
        x, c, n = fits["dev"]
        _, _, r2_contemp = ms.ols(x, c)
        a, b, r2_pred_dev = ms.ols(x, n)
        xt, ct, nt = fits["test"]
        _, _, r2_contemp_test = ms.ols(xt, ct)
        out.append(
            {
                "venue": exchange,
                "asset": asset,
                "interval_s": interval,
                "r2_contemporaneous_dev": round(r2_contemp, 4),
                "r2_contemporaneous_test": round(r2_contemp_test, 4),
                "r2_predictive_dev": round(r2_pred_dev, 5),
                "r2_predictive_test_oos": round(ms.oos_r2(xt, nt, a, b), 5),
                "slope_bps_per_unit": round(b, 4),
                "abs_next_move_bps_p90": round(float(np.nanpercentile(np.abs(nt), 90)), 3),
            }
        )
    return out


def ofi_signals(q: ms.Quotes, interval: int, threshold: float, fit: tuple[float, float]) -> tuple:  # type: ignore[type-arg]
    g = ms.grid(q, interval)
    pred = fit[0] + fit[1] * g.ofi
    direction = np.where(np.isfinite(pred) & (np.abs(pred) > threshold), np.sign(pred), 0).astype(int)
    return g.end, direction


def ofi_taker(asset: str) -> dict[str, Any]:
    exchange = "mexc-futures"
    qd = {d: quotes(exchange, asset, d) for d in DEV + TEST}
    rows = []
    for interval, hmult, thr in OFI_GRID:
        # fit on development days only
        xs, ns = [], []
        for d in DEV:
            g = ms.grid(qd[d], interval)
            xs.append(g.ofi)
            ns.append(ms.returns_bps(g)[1])
        a, b, _ = ms.ols(np.concatenate(xs), np.concatenate(ns))
        res = {}
        for split, days in (("dev", DEV), ("test", TEST)):
            for lat in (100, 400):
                tot, n, gross = 0.0, 0, 0.0
                for d in days:
                    t, direction = ofi_signals(qd[d], interval, thr, (a, b))
                    r = ms.taker_backtest(
                        qd[d], t, direction, horizon_s=interval * hmult, latency_ms=lat, fee_bps=4.0
                    )
                    tot += r.net_total_bps
                    n += r.trades
                    gross += r.gross_bps * r.trades
                res[f"{split}_{lat}ms"] = {
                    "trades": n,
                    "net_total_bps": round(tot, 1),
                    "gross_per_trade_bps": round(gross / n, 3) if n else 0.0,
                }
        rows.append({"interval_s": interval, "horizon_s": interval * hmult, "threshold_bps": thr, **res})
    best = max(rows, key=lambda r: r["dev_100ms"]["net_total_bps"])
    return {"asset": asset, "grid": rows, "chosen_on_dev": best}


def micro_price(asset: str) -> list[dict[str, Any]]:
    """Mean squared error of the mid in h seconds: current mid vs imbalance-weighted mid."""
    out = []
    for h in (1, 10):
        se_mid, se_w, n = 0.0, 0.0, 0
        for d in TEST:
            q = quotes("mexc-futures", asset, d)
            g = ms.grid(q, 1)
            idx = ms.state_at(q, g.end)
            imb = q.bq[idx] / (q.bq[idx] + q.aq[idx])
            weighted = q.bid[idx] * (1 - imb) + q.ask[idx] * imb
            fut = np.append(g.mid[h:], [np.nan] * h)
            m = np.isfinite(fut)
            se_mid += float(np.sum(((fut - g.mid) / g.mid * 1e4)[m] ** 2))
            se_w += float(np.sum(((fut - weighted) / g.mid * 1e4)[m] ** 2))
            n += int(m.sum())
        out.append(
            {
                "asset": asset,
                "horizon_s": h,
                "rmse_mid_bps": round((se_mid / n) ** 0.5, 4),
                "rmse_weighted_mid_bps": round((se_w / n) ** 0.5, 4),
                "improvement_pct": round((1 - (se_w / se_mid) ** 0.5) * 100, 3),
            }
        )
    return out


def cross_venue(asset: str) -> dict[str, Any]:
    stats, leads = [], []
    for day in DEV + TEST:
        qs = {ex: quotes(ex, asset, day, "local_timestamp") for ex in VENUES}
        lo = max(q.t[0] for q in qs.values())
        hi = min(q.t[-1] for q in qs.values())
        ends = np.arange((lo // ms.US + 1) * ms.US, hi, ms.US // 10, dtype="int64")  # 100 ms
        mids = {ex: ms.mids_on_clock(q, ends) for ex, q in qs.items()}
        m = mids["mexc-futures"]
        for other in ("okex-swap", "bitget-futures"):
            dev = (m / mids[other] - 1) * 1e4
            fees = 2 * (TAKER_FEE_BPS["mexc-futures"] + TAKER_FEE_BPS[other])
            r_m = np.diff(np.log(m), prepend=np.nan) * 1e4
            r_o = np.diff(np.log(mids[other]), prepend=np.nan) * 1e4
            ll = ms.lead_lag(r_m, r_o, 10)
            stats.append(
                {
                    "day": day,
                    "pair": f"mexc-{other}",
                    "median_abs_dev_bps": round(float(np.nanmedian(np.abs(dev))), 3),
                    "p99_abs_dev_bps": round(float(np.nanpercentile(np.abs(dev), 99)), 3),
                    "share_above_round_trip_fees": float(np.nanmean(np.abs(dev) > fees)),
                    "round_trip_fees_bps": fees,
                    "lead_lag_corr_100ms": {k: round(v, 3) for k, v in ll.items()},
                }
            )
    # lead rule: the other venue moved more than MEXC over the last second: take on MEXC
    qm = {d: quotes("mexc-futures", asset, d, "local_timestamp") for d in DEV + TEST}
    for other, thr, horizon in LEAD_GRID:
        res = {}
        for split, days in (("dev", DEV), ("test", TEST)):
            for lat in (100, 400):
                tot, n = 0.0, 0
                for d in days:
                    qo = quotes(other, asset, d, "local_timestamp")
                    ends = np.arange((qm[d].t[0] // ms.US + 2) * ms.US, qm[d].t[-1], ms.US, dtype="int64")
                    mo, mm = ms.mids_on_clock(qo, ends), ms.mids_on_clock(qm[d], ends)
                    gap = (np.diff(np.log(mo), prepend=np.nan) - np.diff(np.log(mm), prepend=np.nan)) * 1e4
                    direction = np.where(np.isfinite(gap) & (np.abs(gap) > thr), np.sign(gap), 0).astype(int)
                    r = ms.taker_backtest(
                        qm[d], ends, direction, horizon_s=horizon, latency_ms=lat, fee_bps=4.0
                    )
                    tot += r.net_total_bps
                    n += r.trades
                res[f"{split}_{lat}ms"] = {"trades": n, "net_total_bps": round(tot, 1)}
        leads.append({"leader": other, "threshold_bps": thr, "horizon_s": horizon, **res})
    best = max(leads, key=lambda r: r["dev_100ms"]["net_total_bps"])
    return {"asset": asset, "deviations": stats, "lead_rule_grid": leads, "chosen_on_dev": best}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--registry", type=Path, default=ROOT / "research/experiments/microstructure.jsonl")
    parser.add_argument("--out", type=Path, default=ROOT / "research/experiments/microstructure_results.json")
    args = parser.parse_args()
    files = verify_manifest(ROOT / "research/data_manifests/tardis_cross_venue.json", DATA)
    data_digest = hashlib.sha256("".join(f.sha256 for f in files).encode()).hexdigest()
    registry = TrialRegistry(args.registry, load_hypotheses(ROOT / "research/hypotheses"))
    for hyp, grid_, label in (
        ("H-OFI_TAKER", OFI_GRID, "OFI taker grid x BTC, ETH"),
        ("H-XVENUE_ARB", LEAD_GRID, "lead rule grid x BTC, ETH"),
    ):
        plan = hashlib.sha256(json.dumps([hyp, grid_, DEV, TEST, data_digest]).encode()).hexdigest()
        if plan not in {r.plan_digest for r in registry.reservations()}:
            registry.reserve(hyp, plan, 2 * len(grid_), label)
    result: dict[str, Any] = {"data_digest": data_digest, "dev_days": DEV, "test_days": TEST}
    result["venues"] = venue_stats()
    result["ofi_regressions"] = [r for ex in VENUES for a in ("BTC", "ETH") for r in ofi_regressions(ex, a)]
    result["ofi_taker"] = [ofi_taker(a) for a in ("BTC", "ETH")]
    result["micro_price"] = [r for a in ("BTC", "ETH") for r in micro_price(a)]
    result["cross_venue"] = [cross_venue(a) for a in ("BTC", "ETH")]
    args.out.write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")
    print(f"written {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
