"""Replay the zero-fee MEXC taker tests on the Tokyo quotes of ``scripts/convert_tokyo_tob.py``:
H-XRP_ZEROFEE_TAKER_LEAD_MEXC (XRPUSDT) and H-USDC_ZEROFEE_TAKER_LEAD_MEXC (BTCUSDC, ETHUSDC).

Clock: the receipt time of the Tokyo server, shared by the three recorders. At every quote update
of the lead venue or of MEXC (decision time t), with L the lead mid and MEXC's best bid and ask
in force at t:
  * buy when L > ask x (1 + θ), sell when L < bid x (1 - θ);
  * entry: MEXC taker order filled at the best price in force at t + 5 ms, refused when the
    quantity displayed there is worth less than 50 units of the quote currency;
  * exit: taker at the best price in force 5 ms after the first MEXC update at which the MEXC
    mid reaches L (catch-up), or 5 ms after t + H when it does not; a quote missing at that time
    (disconnection) is replaced by the next quote received;
  * one position at a time; fees: the MEXC API ``takerCommission`` of the symbol read at the run,
    on both legs.
Spot sells assume a base-asset inventory held beside the quote one (the round trip leaves it
unchanged).

Windows: from the first time all three venues quote, development = 2 hours, test = the next 2,
confirmation = the next 24, each counted without the excluded spans (any venue without a quote
for more than 60 s, removed from all three). Trades touching an excluded span are dropped.
The setting with the highest development PnL among those with at least 30 trades is judged once
on the test, beside the placebo (lead quotes of one hour earlier, rotated inside the window).
Reported outside the verdict: the chosen setting with a 20 ms order latency.

Run: poetry run python -I research/hft/run_zerofee_taker.py --symbol XRPUSDT --phase test
     (then --phase confirm)
Output: research/experiments/zerofee_taker_<symbol>.json
"""

from __future__ import annotations

import argparse
import itertools
import json
import math
import sys
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
HYPOTHESES = {
    "XRPUSDT": "H-XRP_ZEROFEE_TAKER_LEAD_MEXC",
    "BTCUSDC": "H-USDC_ZEROFEE_TAKER_LEAD_MEXC",
    "ETHUSDC": "H-USDC_ZEROFEE_TAKER_LEAD_MEXC",
}
LEADS = {"binance": "binance_spot", "okx": "okx_spot"}
THETAS_BP = (0.5, 1.0, 2.0)
HOLDS_S = (1, 2, 5)
LAT_NS = 5_000_000
LAT_SENSITIVITY_NS = 20_000_000
SIZE_QUOTE = 50.0
GAP_NS = 60 * 1_000_000_000
HOUR_NS = 3_600 * 1_000_000_000
MIN_TRADES = 30
DEV_H, TEST_H, CONFIRM_H = 2, 2, 24  # hours (amended before any replay, 2026-10-31 04:45 UTC)
FEES_URL = "https://api.mexc.com/api/v3/exchangeInfo?symbol={symbol}"


def load(symbol: str, venue: str) -> dict[str, np.ndarray]:
    with np.load(ROOT / "data/external/tokyo_tob" / symbol / f"{venue}.npz") as z:
        return {k: z[k] for k in z.files}


def excluded_spans(quotes: list[dict[str, np.ndarray]]) -> list[tuple[int, int]]:
    """Merged spans where some venue had no valid quote for more than 60 s."""
    spans = []
    for q in quotes:
        t = q["t"]
        ok = np.isfinite(q["bid"])
        # a valid quote holds until the next row, valid or not; a NaN row opens a hole
        nxt = np.append(t[1:], t[-1])
        valid_t = t[ok]
        hole_start = np.append(t[~ok], valid_t[-1])  # after a NaN mark, or after the last quote
        after = np.searchsorted(valid_t, hole_start, side="right")
        hole_end = np.where(
            after < len(valid_t), valid_t[np.minimum(after, len(valid_t) - 1)], np.iinfo(np.int64).max
        )
        for s, e in zip(hole_start, hole_end, strict=True):
            if e - s > GAP_NS:
                spans.append((int(s), int(e)))
        quiet = np.flatnonzero(ok & (nxt - t > GAP_NS))
        spans += [(int(t[i]), int(nxt[i])) for i in quiet]
    spans.sort()
    merged: list[tuple[int, int]] = []
    for s, e in spans:
        if merged and s <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))
        else:
            merged.append((s, e))
    return merged


def advance(start: int, hours: float, spans: list[tuple[int, int]]) -> int:
    """End of the window from ``start`` holding ``hours`` of time outside the excluded spans."""
    need = int(hours * HOUR_NS)
    t = start
    for s, e in spans:
        if e <= t:
            continue
        if s - t >= need:
            break
        if s > t:
            need -= s - t
        t = max(t, e)
    return t + need


def asof(q: dict[str, np.ndarray], t: np.ndarray) -> np.ndarray:
    return np.searchsorted(q["t"], t, side="right") - 1


_VALID: dict[int, tuple[np.ndarray, np.ndarray]] = {}  # bid array -> its rows with a quote


def next_valid(q: dict[str, np.ndarray], i: int) -> int:
    """First row at or after ``i`` with a quote (-1 if none)."""
    hit = _VALID.get(id(q["bid"]))
    if hit is None or hit[0] is not q["bid"]:  # the array is kept, so its id cannot be reused
        hit = _VALID[id(q["bid"])] = (q["bid"], np.flatnonzero(np.isfinite(q["bid"])))
    ok = hit[1]
    k = int(np.searchsorted(ok, i))
    return int(ok[k]) if k < len(ok) else -1


def rotated(lead: dict[str, np.ndarray], start: int, end: int) -> dict[str, np.ndarray]:
    """Placebo lead over [start, end): at time t, the quote in force at t - 1 h, wrapped inside."""
    i0 = max(int(asof(lead, np.array([start]))[0]), 0)
    i1 = int(np.searchsorted(lead["t"], end))
    t = lead["t"][i0:i1].copy()
    t[0] = max(t[0], start)
    t = start + (t - start + HOUR_NS) % (end - start)
    order = np.argsort(t, kind="stable")
    return {k: (t if k == "t" else v[i0:i1])[order] for k, v in lead.items()}


def replay(  # noqa: PLR0917 (one call per setting)
    mexc: dict[str, np.ndarray],
    lead: dict[str, np.ndarray],
    start: int,
    end: int,
    spans: list[tuple[int, int]],
    theta_bp: float,
    hold_s: float,
    fee_rt: float,
    lat_ns: int = LAT_NS,
) -> dict[str, object]:
    ts = np.unique(np.concatenate([lead["t"], mexc["t"]]))
    ts = ts[(ts >= start) & (ts < end)]
    li, mi = asof(lead, ts), asof(mexc, ts)
    ok = (li >= 0) & (mi >= 0)
    ts, li, mi = ts[ok], li[ok], mi[ok]
    lmid = (lead["bid"][li] + lead["ask"][li]) / 2
    th = theta_bp * 1e-4
    with np.errstate(invalid="ignore"):
        side = np.where(
            lmid > mexc["ask"][mi] * (1 + th), 1, np.where(lmid < mexc["bid"][mi] * (1 - th), -1, 0)
        )
    sig = np.flatnonzero(side != 0)
    sig_t = ts[sig]
    mmid = (mexc["bid"] + mexc["ask"]) / 2
    span_s = np.array([s for s, _ in spans], dtype=np.int64)
    span_e = np.array([e for _, e in spans], dtype=np.int64)
    pnl, times, refused, caught, dropped = [], [], 0, 0, 0
    j, busy = 0, -1
    while True:
        j += int(np.searchsorted(sig_t[j:], busy, side="right"))
        if j >= len(sig):
            break
        k = sig[j]
        t, s, target = int(ts[k]), int(side[k]), float(lmid[k])
        e_i = int(asof(mexc, np.array([t + lat_ns]))[0])
        if not np.isfinite(mexc["bid"][e_i]):
            busy = t
            continue
        px, qty = (
            (mexc["ask"][e_i], mexc["ask_qty"][e_i]) if s > 0 else (mexc["bid"][e_i], mexc["bid_qty"][e_i])
        )
        if px * qty < SIZE_QUOTE:
            refused += 1
            busy = t
            continue
        lo = int(np.searchsorted(mexc["t"], t + lat_ns, side="right"))
        hi = int(np.searchsorted(mexc["t"], t + int(hold_s * 1e9), side="right"))
        with np.errstate(invalid="ignore"):
            hit = mmid[lo:hi] >= target if s > 0 else mmid[lo:hi] <= target
        if hit.any():
            caught += 1
            exit_decision = int(mexc["t"][lo + int(np.argmax(hit))])
        else:
            exit_decision = t + int(hold_s * 1e9)
        x_i = next_valid(mexc, max(int(asof(mexc, np.array([exit_decision + lat_ns]))[0]), 0))
        # flat again once the exit order is filled: never before its decision + latency (the quote in
        # force then can be older than the entry when MEXC is quiet, which would replay this signal)
        busy = max(int(mexc["t"][x_i]), exit_decision + lat_ns) if x_i >= 0 else end
        a = int(np.searchsorted(span_e, t, side="right"))
        if x_i < 0 or (a < len(span_s) and span_s[a] < busy):
            dropped += 1
            continue
        out = mexc["bid"][x_i] if s > 0 else mexc["ask"][x_i]
        pnl.append(s * (out - px) / px - fee_rt)
        times.append(t)
    return summary(np.array(pnl) * 1e4, times) | {
        "refused_size": refused,
        "caught_up": caught,
        "dropped_gap": dropped,
    }


def summary(pnl_bp: np.ndarray, times: list[int]) -> dict[str, object]:
    n = len(pnl_bp)
    sd = float(pnl_bp.std(ddof=1)) if n > 1 else 0.0
    hours: dict[str, float] = {}
    for t, p in zip(times, pnl_bp, strict=True):
        key = datetime.fromtimestamp(t / 1e9, UTC).strftime("%m-%dT%H")
        hours[key] = round(hours.get(key, 0.0) + float(p), 3)
    return {
        "trades": n,
        "net_bp": round(float(pnl_bp.sum()), 3),
        "mean_bp": round(float(pnl_bp.mean()), 4) if n else 0.0,
        "t_stat": round(float(pnl_bp.mean() / (sd / math.sqrt(n))), 2) if sd > 0 else 0.0,
        "win_rate": round(float((pnl_bp > 0).mean()), 3) if n else 0.0,
        "net_quote_at_50": round(float(pnl_bp.sum()) * 1e-4 * SIZE_QUOTE, 4),
        "positive_hours": sum(v > 0 for v in hours.values()),
        "hours": len(hours),
    }


def taker_fee(symbol: str) -> dict[str, float]:
    url = FEES_URL.format(symbol=symbol)
    req = urllib.request.Request(url, headers={"User-Agent": "dualquant-research/1.0"})  # noqa: S310
    with urllib.request.urlopen(req, timeout=20) as r:  # noqa: S310 (fixed https host)
        sym = json.loads(r.read())["symbols"][0]
    return {"taker": float(sym["takerCommission"]), "maker": float(sym["makerCommission"])}


def iso(ns: int) -> str:
    return datetime.fromtimestamp(ns / 1e9, UTC).isoformat(timespec="seconds")


def main() -> int:  # noqa: PLR0915
    p = argparse.ArgumentParser()
    p.add_argument("--symbol", choices=sorted(HYPOTHESES), required=True)
    p.add_argument("--phase", choices=("test", "confirm"), required=True)
    a = p.parse_args()
    out = ROOT / f"research/experiments/zerofee_taker_{a.symbol}.json"
    mexc = load(a.symbol, "mexc_spot")
    leads = {name: load(a.symbol, v) for name, v in LEADS.items()}
    quotes = [mexc, *leads.values()]
    spans = excluded_spans(quotes)
    t0 = max(int(q["t"][np.isfinite(q["bid"])][0]) for q in quotes)
    data_end = min(int(q["t"][np.isfinite(q["bid"])][-1]) for q in quotes)
    dev_end = advance(t0, DEV_H, spans)
    test_end = advance(dev_end, TEST_H, spans)
    conf_end = advance(test_end, CONFIRM_H, spans)
    need = test_end if a.phase == "test" else conf_end
    if data_end < need:
        raise SystemExit(f"data ends {iso(data_end)}, phase {a.phase} needs {iso(need)}")
    fees = taker_fee(a.symbol)
    fee_rt = 2 * fees["taker"]
    result = json.loads(out.read_text()) if out.exists() else {}
    result |= {
        "hypothesis": HYPOTHESES[a.symbol],
        "symbol": a.symbol,
        "windows": {
            "dev": [iso(t0), iso(dev_end)],
            "test": [iso(dev_end), iso(test_end)],
            "confirm": [iso(test_end), iso(conf_end)],
        },
        "excluded_spans": [[iso(s), iso(e)] for s, e in spans if e > t0 and s < need],
    }
    if a.phase == "test":
        result["fees_at_test"] = fees
        grid = {}
        for (name, lead), theta, hold in itertools.product(leads.items(), THETAS_BP, HOLDS_S):
            r = replay(mexc, lead, t0, dev_end, spans, theta, hold, fee_rt)
            grid[f"{name}_th{theta}_h{hold}"] = {"lead": name, "theta_bp": theta, "hold_s": hold, "dev": r}
            print(name, theta, hold, r["trades"], r["net_bp"], flush=True)
        eligible = {k: v for k, v in grid.items() if v["dev"]["trades"] >= MIN_TRADES}
        result["dev_grid"] = grid
        if not eligible:
            result["verdict"] = "REJECTED"
            result["reason"] = "no setting trades 30 times on the development window"
        else:
            key = max(eligible, key=lambda k: eligible[k]["dev"]["net_bp"])
            c = grid[key]
            lead = leads[c["lead"]]
            test = replay(mexc, lead, dev_end, test_end, spans, c["theta_bp"], c["hold_s"], fee_rt)
            placebo = replay(
                mexc,
                rotated(lead, dev_end, test_end),
                dev_end,
                test_end,
                spans,
                c["theta_bp"],
                c["hold_s"],
                fee_rt,
            )
            slow = replay(
                mexc, lead, dev_end, test_end, spans, c["theta_bp"], c["hold_s"], fee_rt, LAT_SENSITIVITY_NS
            )
            result["chosen"] = {
                "setting": key,
                "test": test,
                "placebo_1h": placebo,
                "latency_20ms_reported_only": slow,
            }
            if test["net_bp"] <= 0 or test["trades"] < MIN_TRADES or placebo["net_bp"] >= test["net_bp"]:
                result["verdict"] = "REJECTED"
            elif test["t_stat"] >= 2:
                result["verdict"] = "AWAITS_CONFIRMATION"
            else:
                result["verdict"] = "INSUFFICIENT_EVIDENCE"
            print("test", test, "placebo", placebo, "20ms", slow, flush=True)
    else:
        if result.get("verdict") != "AWAITS_CONFIRMATION":
            raise SystemExit(f"no confirmation to run: test verdict {result.get('verdict')}")
        c = result["dev_grid"][result["chosen"]["setting"]]
        conf = replay(mexc, leads[c["lead"]], test_end, conf_end, spans, c["theta_bp"], c["hold_s"], fee_rt)
        result["fees_at_confirmation"] = fees
        result["chosen"]["confirm_24h"] = conf
        result["verdict"] = "PROMISING" if conf["net_bp"] > 0 else "REJECTED"
        print("confirm", conf, flush=True)
    out.write_text(json.dumps(result, indent=1) + "\n")
    print("verdict", result["verdict"], "written", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
