"""Engine B (XAU/USD) market-making replay through the FIX gateway and the LD4-like latency.

Without a licensed XAU/USD tick history (Dukascopy's terms forbid robots; see
dualquant.data.xau_ticks), the default input is synthetic and the verdict SOFTWARE_TEST_ONLY.
``--bi5 DIR`` replays Dukascopy hour files a person exported under an agreement with Dukascopy
(named YYYY-MM-DDTHH.bi5, UTC); the ECN spread model (0.10-0.30 USD) is applied to both.
``--mt5 DIR`` replays an export of ``scripts/export_mt5_ticks.py`` (a demo account's own broker
quotes) with the broker's real spread, or with the ECN model under ``--ecn-spread``.

Output: research/experiments/xau_ecn_software_test.json (or xau_ecn_bi5.json, xau_mt5.json).
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from dataclasses import asdict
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


def main() -> int:
    p = argparse.ArgumentParser()
    src = p.add_mutually_exclusive_group()
    src.add_argument("--bi5", type=Path)
    src.add_argument("--mt5", type=Path)
    p.add_argument(
        "--ecn-spread", action="store_true", help="--mt5: replace the broker spread by the ECN model"
    )
    p.add_argument("--hours", type=float, default=6.0)
    p.add_argument("--seed", type=int, default=20261023)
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
        out = ROOT / "research/experiments/xau_mt5.json"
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
    out.write_text(json.dumps(body, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(body["metrics"]), "\nwritten", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
