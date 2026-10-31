"""Replay H-XAU_REAL_DIRECTIONAL: trend, channel breakout and mean reversion on real gold ticks.

Input: the MT5 export of Roi's Dukascopy demo account (``data/external/xau_mt5/
Dukascopy-Bank-SA_Dukascopy-demo-mt5-1``, artifact dukascopy-mt5-ticks-1), read with
``dualquant.data.xau_ticks.read_mt5_dir`` (SHA-256 of every day checked) and shifted by the
measured server offset of +3 h (the manifest's -17 h came from a stale weekend tick).

Grid: one bar per UTC minute, the mid of the last tick of the minute, decided at the minute's
end. Every order is a taker fill at the first tick after the decision (buy at the ask, sell at
the bid) plus 0.20 USD/oz commission per side. No position from 20:58 to 22:05 UTC (daily break)
or while the market is closed (no tick for 5 minutes): positions are closed at 20:58. Rules and
grid as pre-registered; one position at a time per setting.

Run: poetry run python -I research/xau/run_xau_real_directional.py
Output: research/experiments/xau_real_directional.json
"""

from __future__ import annotations

import json
import math
import sys
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from dualquant.data import xau_ticks  # noqa: E402
from dualquant.statistics.overfitting import deflated_sharpe  # noqa: E402

DATA = ROOT / "data/external/xau_mt5/Dukascopy-Bank-SA_Dukascopy-demo-mt5-1"
OFFSET_H = 3.0
COMMISSION = 0.20  # USD per ounce per side
MIN_NS = 60_000_000_000
DEV = ("2026-08-25", "2026-09-27")  # [start, end) UTC days
TEST = ("2026-09-28", "2026-10-24")
GRID = {"trend": (15, 60, 240), "breakout": (30, 60, 240), "meanrev": (30, 60, 240)}
MIN_TRADES = 30
PLACEBO_DRAWS = 1_000
SEED = 7


def day_ns(d: str) -> int:
    return int(datetime.fromisoformat(d).replace(tzinfo=UTC).timestamp()) * 1_000_000_000


class Market:
    """Minute grid with the taker fill available after each minute's end."""

    def __init__(self, ticks: xau_ticks.Ticks) -> None:
        t = ticks.t_ns
        start = t[0] // MIN_NS * MIN_NS
        self.end_ns = start + MIN_NS * (np.arange((t[-1] - start) // MIN_NS + 1) + 1)  # bar ends
        last = np.searchsorted(t, self.end_ns, side="left") - 1  # last tick before the bar's end
        self.mid = (ticks.bid[last] + ticks.ask[last]) / 2
        age = self.end_ns - t[last]
        nxt = np.minimum(last + 1, len(t) - 1)  # first tick after the bar's end
        self.fill_bid, self.fill_ask, self.fill_t = ticks.bid[nxt], ticks.ask[nxt], t[nxt]
        mod = (self.end_ns // MIN_NS) % 1440  # minute of the UTC day at the bar's end
        in_break = (mod >= 20 * 60 + 58) & (mod < 22 * 60 + 5)
        self.open = (age <= 5 * MIN_NS) & ~in_break
        self.force_exit = mod == 20 * 60 + 58
        self.spread = ticks.ask - ticks.bid

    def slice(self, a: str, b: str) -> np.ndarray:
        return np.flatnonzero((self.end_ns > day_ns(a)) & (self.end_ns <= day_ns(b)))


def trade_pnl(m: Market, i_in: int, i_out: int, side: int) -> float:
    entry = m.fill_ask[i_in] if side > 0 else m.fill_bid[i_in]
    exit_ = m.fill_bid[i_out] if side > 0 else m.fill_ask[i_out]
    return side * (exit_ - entry) - 2 * COMMISSION


def run(m: Market, idx: np.ndarray, family: str, n: int) -> list[tuple[int, int, int, float]]:  # noqa: PLR0912 (the three pre-registered rules)
    """(entry bar, exit bar, side, net USD/oz) of every trade inside the bars ``idx``."""
    mid, opn = m.mid, m.open
    trades: list[tuple[int, int, int, float]] = []
    pos, i_in = 0, -1
    half = max(n // 2, 1)

    def close(i: int) -> None:
        nonlocal pos
        trades.append((i_in, i, pos, trade_pnl(m, i_in, i, pos)))
        pos = 0

    for i in idx:
        if pos and (m.force_exit[i] or not opn[i]):
            close(i)
            continue
        if i < n or not opn[i]:
            continue
        window = mid[i - n : i]
        if family == "trend":
            if (m.end_ns[i] // MIN_NS) % n:
                continue
            want = int(np.sign(mid[i] - mid[i - n]))
            if want != pos:
                if pos:
                    close(i)
                if want:
                    pos, i_in = want, i
        elif family == "breakout":
            if pos:
                stop = mid[i - half : i]
                if (
                    (pos > 0 and (mid[i] < stop.min() or mid[i] < window.min()))
                    or (pos < 0 and (mid[i] > stop.max() or mid[i] > window.max()))
                    or i - i_in >= n
                ):
                    close(i)
            elif mid[i] > window.max():
                pos, i_in = 1, i
            elif mid[i] < window.min():
                pos, i_in = -1, i
        else:
            w = mid[i - n + 1 : i + 1]
            sd = w.std()
            if sd == 0:
                continue
            z = (mid[i] - w.mean()) / sd
            if pos:
                if (pos > 0 and z >= 0) or (pos < 0 and z <= 0) or i - i_in >= n:
                    close(i)
            elif z > 2:
                pos, i_in = -1, i
            elif z < -2:
                pos, i_in = 1, i
    return trades


def summary(trades: list[tuple[int, int, int, float]], m: Market, idx: np.ndarray) -> dict[str, object]:
    pnl = np.array([p for *_, p in trades])
    n = len(pnl)
    sd = float(pnl.std(ddof=1)) if n > 1 else 0.0
    weeks: dict[str, float] = {}
    for i_in, _, _, p in trades:
        iso = datetime.fromtimestamp(m.end_ns[i_in] / 1e9, UTC).isocalendar()
        k = f"{iso.year}-W{iso.week:02d}"
        weeks[k] = weeks.get(k, 0.0) + p
    seconds = (m.end_ns[idx[-1]] - m.end_ns[idx[0]]) / 1e9
    return {
        "trades": n,
        "net_usd_per_oz": round(float(pnl.sum()), 3),
        "mean_usd_per_oz": round(float(pnl.mean()), 4) if n else 0.0,
        "t_stat": round(float(pnl.mean() / (sd / math.sqrt(n))), 2) if sd > 0 else 0.0,
        "win_rate": round(float((pnl > 0).mean()), 3) if n else 0.0,
        "gross_usd_per_oz": round(float(pnl.sum() + 2 * COMMISSION * n), 3),
        "usd_per_second_at_1_lot": round(float(pnl.sum()) * 100 / seconds, 5),
        "max_drawdown_usd_per_oz": round(
            float(np.max(np.maximum.accumulate(np.cumsum(pnl)) - np.cumsum(pnl))), 3
        )
        if n
        else 0.0,
        "positive_weeks": sum(v > 0 for v in weeks.values()),
        "weeks": len(weeks),
    }


def placebo(m: Market, idx: np.ndarray, trades: list[tuple[int, int, int, float]]) -> dict[str, object]:
    """Random entries: same count, holds and hours of the day as the rule's trades."""
    rng = np.random.default_rng(SEED)
    pool = idx[m.open[idx]]
    pool_hour = (m.end_ns[pool] // (60 * MIN_NS)) % 24
    forced = np.append(np.flatnonzero(m.force_exit | ~m.open), len(m.mid) - 1)
    i_in = np.array([x[0] for x in trades])
    hold = np.array([x[1] - x[0] for x in trades])
    hour = (m.end_ns[i_in] // (60 * MIN_NS)) % 24
    groups = [(np.flatnonzero(hour == h), pool[pool_hour == h]) for h in np.unique(hour)]
    totals = np.empty(PLACEBO_DRAWS)
    for d in range(PLACEBO_DRAWS):
        j = np.empty(len(trades), dtype=np.int64)
        for k, cand in groups:
            j[k] = cand[rng.integers(len(cand), size=len(k))]
        stop = forced[np.searchsorted(forced, j, side="right")]
        out = np.minimum(j + hold, stop)
        side = rng.choice((-1, 1), size=len(j))
        entry = np.where(side > 0, m.fill_ask[j], m.fill_bid[j])
        exit_ = np.where(side > 0, m.fill_bid[out], m.fill_ask[out])
        totals[d] = float((side * (exit_ - entry) - 2 * COMMISSION).sum())
    rule = sum(p for *_, p in trades)
    return {
        "draws": PLACEBO_DRAWS,
        "mean_net": round(float(totals.mean()), 3),
        "p95_net": round(float(np.quantile(totals, 0.95)), 3),
        "share_beaten": round(float((totals < rule).mean()), 4),
    }


def main() -> int:
    ticks, manifest = xau_ticks.read_mt5_dir(DATA)
    shift = round((OFFSET_H - float(manifest["server_offset_hours"])) * 3_600_000) * 1_000_000
    ticks = xau_ticks.Ticks(ticks.t_ns - shift, ticks.bid, ticks.ask, ticks.bid_qty, ticks.ask_qty)
    breaks = xau_ticks.daily_break_hour_utc(ticks)
    m = Market(ticks)
    dev, test = m.slice(*DEV), m.slice(*TEST)
    result: dict[str, object] = {
        "hypothesis": "H-XAU_REAL_DIRECTIONAL",
        "ticks": len(ticks),
        "median_spread_usd": round(float(np.median(m.spread)), 3),
        "daily_break_hour_utc_median": round(float(np.median(list(breaks.values()))), 2),
        "dev": DEV,
        "test": TEST,
    }
    print(result, flush=True)
    grid, test_sharpes = {}, []
    for fam, values in GRID.items():
        for n in values:
            d, t = run(m, dev, fam, n), run(m, test, fam, n)
            grid[f"{fam}_{n}"] = {"dev": summary(d, m, dev), "test_all_reported": summary(t, m, test)}
            p = np.array([x[-1] for x in t])
            test_sharpes.append(float(p.mean() / p.std(ddof=1)) if len(p) > 1 and p.std() > 0 else 0.0)
            print(fam, n, "dev", grid[f"{fam}_{n}"]["dev"]["net_usd_per_oz"], "trades", len(d), flush=True)
    result["grid"] = grid
    verdicts = {}
    for fam, values in GRID.items():
        ok = [n for n in values if grid[f"{fam}_{n}"]["dev"]["trades"] >= MIN_TRADES]
        if not ok:
            verdicts[fam] = {"verdict": "REJECTED", "reason": "fewer than 30 development trades"}
            continue
        n = max(ok, key=lambda v: grid[f"{fam}_{v}"]["dev"]["net_usd_per_oz"])
        t = run(m, test, fam, n)
        s = summary(t, m, test)
        plc = placebo(m, test, t) if t else {"share_beaten": 0.0}
        pnl = np.array([x[-1] for x in t])
        dsr = deflated_sharpe(pnl, test_sharpes, 9).dsr if len(pnl) > 2 else 0.0
        if s["net_usd_per_oz"] <= 0 or s["trades"] < MIN_TRADES or plc["share_beaten"] < 0.95:
            v = "REJECTED"
        elif s["t_stat"] >= 2 and dsr > 0.95:
            v = "PROMISING"
        else:
            v = "INSUFFICIENT_EVIDENCE"
        verdicts[fam] = {"setting": n, "test": s, "placebo": plc, "dsr_9_trials": round(dsr, 4), "verdict": v}
        print(fam, verdicts[fam], flush=True)
    result["families"] = verdicts
    out = ROOT / "research/experiments/xau_real_directional.json"
    out.write_text(json.dumps(result, indent=1, default=lambda o: o.item()) + "\n")
    print("written", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
