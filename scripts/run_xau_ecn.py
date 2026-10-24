"""Engine B (XAU/USD) market-making replay through the FIX gateway and the LD4-like latency.

Without a licensed XAU/USD tick history (Dukascopy's terms forbid robots; see
dualquant.data.xau_ticks), the default input is synthetic and the verdict SOFTWARE_TEST_ONLY.
``--bi5 DIR`` replays Dukascopy hour files a person exported under an agreement with Dukascopy
(named YYYY-MM-DDTHH.bi5, UTC); the ECN spread model (0.10-0.30 USD) is applied to both.
``--mt5 DIR`` replays an export of ``scripts/export_mt5_ticks.py`` (a demo account's own broker
quotes) with the broker's real spread, or with the ECN model under ``--ecn-spread``.

Output: research/experiments/xau_ecn_software_test.json (or xau_ecn_bi5.json, xau_mt5_<latency>ms.json).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
from dataclasses import asdict, replace
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dualquant.config.loader import load_config  # noqa: E402
from dualquant.data.xau_ticks import (  # noqa: E402
    EcnSpreadModel,
    Ticks,
    daily_break_hour_utc,
    read_bi5,
    read_mt5_dir,
    synthetic_xau,
)
from dualquant.research.registry import TrialRegistry, load_hypotheses  # noqa: E402
from dualquant.simulation.xau_ecn import XauEcnConfig, metrics, replay  # noqa: E402
from dualquant.strategies.glft_quoter import QuoterParams  # noqa: E402


def load_bi5(directory: Path) -> Ticks:
    parts = []
    for f in sorted(directory.glob("*.bi5")):
        start = int(datetime.strptime(f.stem, "%Y-%m-%dT%H").replace(tzinfo=UTC).timestamp() * 1e9)
        parts.append(read_bi5(f, start))
    cols = [
        np.concatenate([getattr(p, c) for p in parts]) for c in ("t_ns", "bid", "ask", "bid_qty", "ask_qty")
    ]
    return Ticks(*cols)


MT5_HYPOTHESES = {"Tickmill": "H-MM_XAU_TICKMILL", "Dukascopy": "H-MM_XAU_DUKASCOPY"}
MT5_LATENCIES_MS = (0.1, 50.0)  # pre-registered: LD4 hosting, then a private VPS to the MT5 server


def mt5_hypothesis(company: str) -> str:
    """The hypothesis pre-registered for this broker's export; an unknown broker has none."""
    for name, hyp in MT5_HYPOTHESES.items():
        if name.lower() in company.lower():
            return hyp
    raise ValueError(f"no pre-registered hypothesis for MT5 export of {company!r}")


def reserve_mt5(manifest: dict[str, object], cfg: XauEcnConfig) -> str:
    """Charge the whole pre-registered plan (both latencies) once, before any replay."""
    hyp = mt5_hypothesis(str(manifest["company"]))
    body = [hyp, manifest["source_sha256"], MT5_LATENCIES_MS, repr(cfg)]
    plan = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
    registry = TrialRegistry(
        ROOT / "research/experiments/microstructure.jsonl", load_hypotheses(ROOT / "research/hypotheses")
    )
    if plan not in {r.plan_digest for r in registry.reservations()}:
        registry.reserve(
            hyp, plan, len(MT5_LATENCIES_MS), f"GLFT gold engine on {manifest['company']} demo ticks"
        )
    return plan


def one_week(raw: Ticks, week_from: str) -> Ticks:
    """The ticks of the 7 days starting at a Saturday 00:00 UTC (gold is shut then)."""
    day = datetime.strptime(week_from, "%Y-%m-%d").replace(tzinfo=UTC)
    if day.weekday() != 5:
        raise SystemExit(f"--week-from {week_from} is not a Saturday")
    lo = int(day.timestamp() * 1e9)
    keep = (raw.t_ns >= lo) & (raw.t_ns < lo + 7 * 86_400 * 10**9)
    week = Ticks(*(getattr(raw, c)[keep] for c in ("t_ns", "bid", "ask", "bid_qty", "ask_qty")))
    if not len(week):
        raise SystemExit(f"no tick in the week from {week_from}")
    return week


def main() -> int:
    p = argparse.ArgumentParser()
    src = p.add_mutually_exclusive_group()
    src.add_argument("--bi5", type=Path)
    src.add_argument("--mt5", type=Path)
    p.add_argument(
        "--ecn-spread", action="store_true", help="--mt5: replace the broker spread by the ECN model"
    )
    p.add_argument("--latency-ms", type=float, choices=MT5_LATENCIES_MS, default=MT5_LATENCIES_MS[0])
    p.add_argument("--hours", type=float, default=6.0)
    p.add_argument("--seed", type=int, default=20261023)
    p.add_argument(
        "--week-from",
        help="--mt5: replay only the 7 days from this UTC date (YYYY-MM-DD, a Saturday: gold is shut)",
    )
    a = p.parse_args()
    extra: dict[str, object] = {}
    apply_ecn = True
    if a.mt5 is not None:
        raw, manifest = read_mt5_dir(a.mt5)
        verdict, source = (
            "NOT_VALIDATED",
            f"MT5 export {manifest['company']} {manifest['server']} {manifest['symbol']}",
        )
        apply_ecn = a.ecn_spread
        extra = {
            "server_offset_hours": manifest["server_offset_hours"],
            "daily_break_hour_utc": daily_break_hour_utc(raw),
        }
        out = ROOT / f"research/experiments/xau_mt5_{a.latency_ms:g}ms.json"
        if a.week_from is not None:
            raw = one_week(raw, a.week_from)
            extra["week_from"] = a.week_from
            out = out.with_name(f"xau_mt5_{a.latency_ms:g}ms_{a.week_from}.json")
    elif a.bi5 is None:
        start = int(datetime(2026, 10, 21, 7, tzinfo=UTC).timestamp() * 1e9)
        raw, verdict, source = (
            synthetic_xau(a.seed, start, a.hours),
            "SOFTWARE_TEST_ONLY",
            f"synthetic seed {a.seed}",
        )
        out = ROOT / "research/experiments/xau_ecn_software_test.json"
    else:
        raw, verdict, source = load_bi5(a.bi5), "NOT_VALIDATED", f"bi5 files in {a.bi5}"
        out = ROOT / "research/experiments/xau_ecn_bi5.json"
    ticks = EcnSpreadModel().apply(raw) if apply_ecn else raw
    spreads = ticks.ask - ticks.bid
    # quotes-only data has no trades to fit lambda(delta) = A exp(-k delta): A and k are assumptions
    cfg = XauEcnConfig(QuoterParams(gamma=0.1, a=0.5, k=0.3, sigma0=3.5, ofi_slope=0.5))
    if a.mt5 is not None:
        extra["plan"] = reserve_mt5(manifest, cfg)
        lat = round(a.latency_ms * 1e6)
        cfg = replace(cfg, latency_mean_ns=lat, latency_jitter_ns=lat // 5)
        extra["latency_ms"] = a.latency_ms
    config = load_config(ROOT / "config")
    with tempfile.TemporaryDirectory() as tmp:
        res = replay(ticks, cfg, config.risk_b, Path(tmp))
    body = {
        "verdict": verdict,
        "source": source,
        "ticks": len(ticks),
        "spread": "ECN model 0.10-0.30 USD" if apply_ecn else "broker quotes as recorded",
        **extra,
        "spread_usd": {
            "min": float(spreads.min()),
            "median": float(np.median(spreads)),
            "max": float(spreads.max()),
        },
        "config": {
            k: str(v) if not isinstance(v, int | float) else v
            for k, v in asdict(cfg).items()
            if k != "quoter"
        },
        "quoter": asdict(cfg.quoter),
        "metrics": metrics(res, ticks),
        "quotes_refused": res.quotes_refused,
    }
    if a.week_from is not None:  # pooled over the weeks by the aggregation step
        body["pnl_per_minute"] = np.diff(np.array(res.equity_1s)[::60]).round(6).tolist()
    out.write_text(json.dumps(body, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(body["metrics"]), "\nwritten", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
