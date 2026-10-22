"""Acquire MEXC Futures public data into immutable, verified snapshots (spec §7).

Read-only public endpoints; no key is used or accepted. For each interval the script walks back
from the last closed bar until the venue returns an empty window (MEXC keeps ~30 days of
1-minute bars), checks quality, and writes ``data/raw/mexc/<name>.csv.gz`` + manifest.
Funding history and the contract detail (with a short top-of-book spread sample) are frozen
too. Usage: poetry run python -I scripts/acquire_mexc.py [--symbol BTC_USDT] [--intervals Min1,Min5] [--max-days 800]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dualquant.data.mexc import INTERVAL_SECONDS, MAX_BARS_PER_REQUEST, MexcPublicClient  # noqa: E402
from dualquant.data.quality import Severity, check_bars  # noqa: E402
from dualquant.data.snapshots import write_snapshot  # noqa: E402

MAX_DAYS_BACK = 800


def _walk_back(
    client: MexcPublicClient, symbol: str, interval: str, end_s: int, max_days: int = MAX_DAYS_BACK
) -> pd.DataFrame:
    step = INTERVAL_SECONDS[interval]
    window = MAX_BARS_PER_REQUEST * step
    chunks, stop = [], end_s
    while end_s - stop < max_days * 86_400:
        part = client.klines(symbol, interval, stop - window, stop)
        if part.empty:
            break
        chunks.append(part)
        stop -= window
    if not chunks:
        raise SystemExit(f"no {interval} data returned for {symbol}")
    frame = pd.concat(chunks[::-1])
    frame = frame[~frame.index.duplicated(keep="first")].sort_index()
    frame.attrs.update(chunks[0].attrs)
    return frame


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--symbol", default="BTC_USDT")
    parser.add_argument("--intervals", default="Min1,Min5")
    parser.add_argument("--out", type=Path, default=ROOT / "data/raw/mexc")
    parser.add_argument("--spread-samples", type=int, default=20)
    parser.add_argument("--max-days", type=int, default=MAX_DAYS_BACK, help="history walked back, in days")
    args = parser.parse_args()
    client = MexcPublicClient()
    retrieved = datetime.now(UTC).replace(microsecond=0)
    meta = {"retrieved_at": retrieved.isoformat(), "tool": "scripts/acquire_mexc.py", "provider": "MEXC"}
    written = []
    for interval in args.intervals.split(","):
        step = INTERVAL_SECONDS[interval]
        end_s = int(time.time()) // step * step - step  # last bar is closed and settled
        frame = _walk_back(client, args.symbol, interval, end_s, args.max_days)
        quality = check_bars(frame, pd.Timedelta(seconds=step))
        critical = [f for f in quality.findings if f.severity is Severity.CRITICAL]
        if critical:
            raise SystemExit(f"{interval}: critical quality findings, nothing written: {critical}")
        name = f"{args.symbol}_{interval}_{frame.index[0]:%Y%m%dT%H%M}_{frame.index[-1]:%Y%m%dT%H%M}"
        findings = [
            {
                "check": f.check,
                "severity": f.severity.value,
                "count": f.count,
                "action": f.action,
                "sample": list(f.sample),
            }
            for f in quality.findings
        ]
        written.append(
            write_snapshot(
                frame, args.out, name, {**meta, "interval": interval, "quality_findings": findings}
            )
        )
    funding = client.funding_history(args.symbol)
    name = f"{args.symbol}_funding_{funding.index[0]:%Y%m%dT%H%M}_{funding.index[-1]:%Y%m%dT%H%M}"
    written.append(write_snapshot(funding, args.out, name, meta))

    detail = client.contract_detail(args.symbol)
    spreads, tick = [], float(detail["priceUnit"])
    for _ in range(args.spread_samples):
        bid, ask, _ts = client.top_of_book(args.symbol)
        spreads.append(round((ask - bid) / tick))
        time.sleep(1.0)
    detail_doc = {
        **meta,
        "endpoint": "contract/detail",
        "contract_detail": detail,
        "top_of_book_spread_ticks": {
            "samples": len(spreads),
            "median": float(np.median(spreads)),
            "max": int(max(spreads)),
            "note": "instantaneous sample at retrieval time, not a historical spread",
        },
    }
    path = args.out / f"{args.symbol}_contract_detail_{retrieved:%Y%m%d}.json"
    body = json.dumps(detail_doc, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    if not path.exists():
        path.write_text(body, encoding="utf-8")
    written.append(path)
    for p in written:
        print(p.relative_to(ROOT), hashlib.sha256(p.read_bytes()).hexdigest()[:16])
    print(f"{client.requests} requests")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
