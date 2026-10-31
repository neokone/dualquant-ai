"""Replay H-XAU_TREND240_LONG_HISTORY: the trend and mean-reversion 240-minute settings of
H-XAU_REAL_DIRECTIONAL, unchanged, on years of MT5 one-minute bars (``scripts/export_mt5_m1.py``).

Bars are built on bid prices and stamped in server time: UTC = server - 3 h while the United
States observe daylight saving time, - 2 h otherwise, checked by the daily break (expected at
17:00 New York). A decision at the close of bar k is filled at the open of bar k + 1: bid at the
open, ask at the open plus the spread, the spread being the larger of the bar's own spread and
the 75th percentile of the tick spread of the same UTC hour on the 9 weeks of ticks. Commission
0.20 USD/oz per side. No position from 16:58 to 18:05 New York (the daily break, 20:58-22:05 UTC
in summer as in the tick replay) or while no bar arrived for 5 minutes. The rules are those of
``run_xau_real_directional.run``; the 9 settings are all replayed for the Deflated Sharpe.

Run: poetry run python -I research/xau/run_xau_trend240_long.py <export folder>
Output: research/experiments/xau_trend240_long_history.json
"""

from __future__ import annotations

import csv
import gzip
import hashlib
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_xau_real_directional as rd

ROOT = rd.ROOT
NY = ZoneInfo("America/New_York")
JUDGED = {"trend": 240, "meanrev": 240}


def read_bars(folder: Path) -> dict[str, np.ndarray]:
    manifest = json.loads((folder / "manifest_m1.json").read_text(encoding="utf-8"))
    point = float(manifest["point"])
    cols: dict[str, list[float]] = {"time": [], "open": [], "close": [], "spread": []}
    for name, meta in sorted(manifest["files"].items()):
        raw = (folder / name).read_bytes()
        if hashlib.sha256(raw).hexdigest() != meta["sha256"]:
            raise ValueError(f"{name}: SHA-256 differs from the manifest")
        for r in csv.DictReader(gzip.decompress(raw).decode().splitlines()):
            cols["time"].append(int(r["time"]))
            cols["open"].append(float(r["open"]))
            cols["close"].append(float(r["close"]))
            cols["spread"].append(int(r["spread"]) * point)
    out = {k: np.asarray(v) for k, v in cols.items()}
    # copy_rates_range includes its end, so a bar at exactly a month boundary can come twice
    keep = np.concatenate([[True], np.diff(out["time"]) != 0])
    out = {k: v[keep] for k, v in out.items()}
    if np.any(np.diff(out["time"]) <= 0):
        raise ValueError("bars not strictly increasing in time")
    return out


def _ny_dst(utc_s: np.ndarray) -> np.ndarray:
    """Whether New York observes daylight saving time on each UTC day (day-level is enough here)."""
    day = utc_s // 86_400
    uniq, inv = np.unique(day, return_inverse=True)
    dst = np.array(
        [bool(datetime.fromtimestamp(int(d) * 86_400 + 43_200, UTC).astimezone(NY).dst()) for d in uniq]
    )
    return dst[inv]


def to_utc(server_s: np.ndarray) -> np.ndarray:
    """Server seconds -> UTC seconds: UTC+3 during US daylight saving time, UTC+2 otherwise."""
    return np.where(_ny_dst(server_s - 3 * 3600), server_s - 3 * 3600, server_s - 2 * 3600)


def hourly_p75_spread() -> np.ndarray:
    ticks, manifest = rd.xau_ticks.read_mt5_dir(rd.DATA)
    shift = round((rd.OFFSET_H - float(manifest["server_offset_hours"])) * 3_600_000) * 1_000_000
    hour = ((ticks.t_ns - shift) // 3_600_000_000_000) % 24
    spread = ticks.ask - ticks.bid
    p75 = np.array([np.quantile(spread[hour == h], 0.75) if np.any(hour == h) else np.nan for h in range(24)])
    return np.where(np.isnan(p75), np.nanmax(p75), p75)  # an hour without ticks (break): the worst hour


class BarMarket:
    """Same fields as ``run_xau_real_directional.Market``, from one-minute bars."""

    def __init__(self, bars: dict[str, np.ndarray], p75: np.ndarray) -> None:
        t = to_utc(bars["time"]).astype(np.int64) * 1_000_000_000  # bar start, UTC ns
        start = t[0]
        grid_start = start + rd.MIN_NS * np.arange((t[-1] - start) // rd.MIN_NS + 1)
        self.end_ns = grid_start + rd.MIN_NS
        k = np.searchsorted(t, grid_start, side="right") - 1  # last bar started at or before
        hour = (grid_start // 3_600_000_000_000) % 24
        s_bar = np.maximum(bars["spread"], p75[(t // 3_600_000_000_000) % 24])
        self.mid = bars["close"][k] + s_bar[k] / 2
        nxt = np.minimum(k + 1, len(t) - 1)  # the next bar's open fills the decision
        self.fill_bid = bars["open"][nxt]
        self.fill_ask = bars["open"][nxt] + s_bar[nxt]
        age = grid_start - t[k]
        utc_min = self.end_ns // rd.MIN_NS
        ny_min = (utc_min + np.where(_ny_dst(self.end_ns // 1_000_000_000), -240, -300)) % 1440
        in_break = (ny_min >= 16 * 60 + 58) & (ny_min < 18 * 60 + 5)
        self.open = (age <= 5 * rd.MIN_NS) & ~in_break
        self.force_exit = ny_min == 16 * 60 + 58
        self.spread = s_bar
        self.hour = hour

    def slice(self, a: str, b: str) -> np.ndarray:
        return np.flatnonzero((self.end_ns > rd.day_ns(a)) & (self.end_ns <= rd.day_ns(b)))


def daily_break_check(m: BarMarket, t_utc_ns: np.ndarray) -> dict[str, float]:
    """Share of days whose longest pause starts within 10 min of 17:00 New York."""
    gaps = np.diff(t_utc_ns)
    days: dict[str, tuple[int, int]] = {}
    for i in np.flatnonzero(gaps > 30 * rd.MIN_NS):
        d = datetime.fromtimestamp(t_utc_ns[i] / 1e9, UTC).astimezone(NY)
        key = d.date().isoformat()
        if key not in days or gaps[i] > days[key][1]:
            days[key] = (d.hour * 60 + d.minute, int(gaps[i]))
    near = [abs(v[0] + 1 - 17 * 60) <= 10 for v in days.values()]
    return {"days": len(days), "share_at_17h_new_york": round(float(np.mean(near)), 3) if near else 0.0}


def by_period(m: BarMarket, trades: list[tuple[int, int, int, float]], fmt: str) -> dict[str, float]:
    out: dict[str, float] = {}
    for i_in, _, _, p in trades:
        d = datetime.fromtimestamp(m.end_ns[i_in] / 1e9, UTC)
        key = f"{d.year}-Q{(d.month - 1) // 3 + 1}" if fmt == "quarter" else str(d.year)
        out[key] = round(out.get(key, 0.0) + p, 3)
    return out


def main() -> int:
    folder = Path(sys.argv[1])
    bars = read_bars(folder)
    t_utc_ns = to_utc(bars["time"]).astype(np.int64) * 1_000_000_000
    m = BarMarket(bars, hourly_p75_spread())
    first = datetime.fromtimestamp(m.end_ns[0] / 1e9, UTC).date().isoformat()
    idx = m.slice(first, "2026-08-25")
    result: dict[str, object] = {
        "hypothesis": "H-XAU_TREND240_LONG_HISTORY",
        "bars": len(bars["time"]),
        "first_bar_utc": first,
        "break_check": daily_break_check(m, t_utc_ns),
        "median_cost_spread_usd": round(float(np.median(m.spread)), 3),
    }
    print(result, flush=True)
    runs, sharpes = {}, []
    for fam, values in rd.GRID.items():
        for n in values:
            tr = rd.run(m, idx, fam, n)
            p = np.array([x[-1] for x in tr])
            sharpes.append(float(p.mean() / p.std(ddof=1)) if len(p) > 1 and p.std() > 0 else 0.0)
            runs[(fam, n)] = tr
            print(fam, n, len(tr), round(float(p.sum()), 1), flush=True)
    result["all_settings_reported"] = {f"{f}_{n}": rd.summary(tr, m, idx) for (f, n), tr in runs.items()}
    judged = {}
    for fam, n in JUDGED.items():
        tr = runs[(fam, n)]
        s = rd.summary(tr, m, idx)
        q = by_period(m, tr, "quarter")
        plc = rd.placebo(m, idx, tr)
        pnl = np.array([x[-1] for x in tr])
        dsr = rd.deflated_sharpe(pnl, sharpes, 9).dsr
        share_q = float(np.mean([v > 0 for v in q.values()]))
        if s["net_usd_per_oz"] <= 0 or s["t_stat"] < 2 or share_q < 0.6 or plc["share_beaten"] < 0.95:
            v = "REJECTED"
        elif dsr > 0.95:
            v = "PROMISING"
        else:
            v = "INSUFFICIENT_EVIDENCE"
        judged[f"{fam}_{n}"] = {
            "summary": s,
            "years": by_period(m, tr, "year"),
            "quarters": q,
            "positive_quarter_share": round(share_q, 3),
            "placebo": plc,
            "dsr_9_trials": round(dsr, 4),
            "verdict": v,
        }
        print(fam, n, judged[f"{fam}_{n}"], flush=True)
    result["judged"] = judged
    out = ROOT / "research/experiments/xau_trend240_long_history.json"
    out.write_text(json.dumps(result, indent=1, default=lambda o: o.item()) + "\n")
    print("written", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
