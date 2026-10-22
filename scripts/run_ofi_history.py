"""Stability of the order-flow-imbalance relation on OKX BTC-USDT-SWAP, one free day per quarter
since 2020 (descriptive: no parameter is chosen, no trial is charged).

For each day: contemporaneous R² of 10 s mid returns on OFI (Cont, Kukanov, Stoikov 2014), the
predictive R² of the next 10 s, spread and the share of 10 s moves larger than MEXC's round-trip
taker fees (8 bp).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dualquant.data.tardis import verify_manifest  # noqa: E402
from dualquant.research import microstructure as ms  # noqa: E402


def main() -> int:
    data = ROOT / "data/external/tardis"
    files = verify_manifest(ROOT / "research/data_manifests/tardis_okx_history.json", data)
    rows = []
    for f in sorted((x for x in files if x.data_type == "quotes"), key=lambda x: x.day):
        q = ms.load_quotes(data / f.path)
        g = ms.grid(q, 10)
        c, n = ms.returns_bps(g)
        _, _, r2c = ms.ols(g.ofi, c)
        _, _, r2p = ms.ols(g.ofi, n)
        rows.append(
            {
                "day": f.day,
                "updates": len(q.t),
                "median_spread_bps": round(float(np.median((q.ask - q.bid) / q.mid * 1e4)), 4),
                "r2_contemporaneous_10s": round(r2c, 4),
                "r2_predictive_10s_in_sample": round(r2p, 5),
                "share_10s_moves_above_8bp": round(float(np.nanmean(np.abs(c) > 8)), 5),
            }
        )
        print(json.dumps(rows[-1]), flush=True)
    out = ROOT / "research/experiments/ofi_history_okx.json"
    out.write_text(json.dumps(rows, indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
