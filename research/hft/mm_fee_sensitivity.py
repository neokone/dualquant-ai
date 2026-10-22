"""Maker-fee sensitivity of the H-MM_GLFT configurations chosen on the development days.

Not a selection step: the configurations are read from mm_glft_results.json and only re-run on
the test days with other maker fees, to answer whether the verdict depends on the fee tier.
Tiers: MEXC public base 0.01 % (the backtest), 0 % (the MEXC maker promotion observed on some
contracts, config/instruments) and -0.005 % (the best Binance Futures liquidity-provider rebate,
the tier hftbacktest's own market-making tutorials assume).
Output: research/experiments/mm_glft_fee_sensitivity.json.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # run with python -I: no implicit script dir
from mm_backtest import ROOT, TEST, run

MAKER_TIERS = (0.0001, 0.0, -0.00005)


def main() -> int:
    chosen = json.loads((ROOT / "research/experiments/mm_glft_results.json").read_text())["chosen"]
    rows = []
    for latency, c in chosen.items():
        for maker in MAKER_TIERS:
            test = {
                d: run(d, c["half_spread_ticks"], c["skew_ticks_per_contract"], int(latency), maker)
                for d in TEST
            }
            row = {
                "latency_ms": int(latency),
                "half_spread_ticks": c["half_spread_ticks"],
                "skew_ticks_per_contract": c["skew_ticks_per_contract"],
                "maker_fee": maker,
                "test": test,
                "test_net_usdt": round(sum(t["net_usdt"] for t in test.values()), 6),
            }
            rows.append(row)
            print(json.dumps(row), flush=True)
    out = ROOT / "research/experiments/mm_glft_fee_sensitivity.json"
    out.write_text(json.dumps(rows, indent=1) + "\n")
    print("written", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
