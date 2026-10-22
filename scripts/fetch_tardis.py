"""Download the free Tardis.dev days used by the HFT research and write their manifest.

Files go to data/external/tardis (ignored by git: the licence forbids redistribution); the
manifest with sizes and SHA-256 goes to research/data_manifests/ and is committed.

Usage: poetry run python -I scripts/fetch_tardis.py --plan cross_venue|okx_history|mexc_l2
"""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dualquant.common.errors import DataError  # noqa: E402
from dualquant.data.tardis import TardisFile, fetch, write_manifest  # noqa: E402

RECENT = [date(2026, m, 1) for m in (7, 8, 9, 10)]  # MEXC Futures is recorded since 2026-06-25
QUARTERLY = [
    date(y, m, 1) for y in range(2020, 2027) for m in (1, 4, 7, 10) if date(y, m, 1) <= date(2026, 10, 1)
]

PLANS: dict[str, list[tuple[str, str, str, list[date]]]] = {
    # same days, same instruments, three venues: spreads, order flow imbalance, cross-venue gaps
    "cross_venue": [
        (ex, dt, sym, RECENT)
        for ex, syms in (
            ("mexc-futures", ("BTC_USDT", "ETH_USDT")),
            ("okex-swap", ("BTC-USDT-SWAP", "ETH-USDT-SWAP")),
            ("bitget-futures", ("BTCUSDT", "ETHUSDT")),
        )
        for sym in syms
        for dt in ("quotes", "trades")
    ],
    # one venue across regimes since 2020: is a microstructure effect stable over time?
    "okx_history": [("okex-swap", dt, "BTC-USDT-SWAP", QUARTERLY) for dt in ("quotes", "trades")],
    # full depth updates for the queue-aware market-making backtest
    "mexc_l2": [("mexc-futures", dt, "BTC_USDT", RECENT) for dt in ("incremental_book_L2", "trades")],
}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--plan", required=True, choices=sorted(PLANS))
    parser.add_argument("--root", type=Path, default=ROOT / "data/external/tardis")
    args = parser.parse_args()
    rows: list[TardisFile] = []
    missing: list[str] = []
    for exchange, data_type, symbol, days in PLANS[args.plan]:
        for day in days:
            try:
                row = fetch(exchange, data_type, day, symbol, args.root)
            except DataError as exc:
                missing.append(f"{exchange} {data_type} {symbol} {day}: {exc}")
                print("missing", missing[-1], flush=True)
                continue
            rows.append(row)
            print(f"ok {row.path} {row.size / 1e6:.1f} MB", flush=True)
    write_manifest(rows, ROOT / f"research/data_manifests/tardis_{args.plan}.json")
    print(f"{len(rows)} files, {len(missing)} missing")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
