"""H-MM_AS_OFI: calibrate on the development days, run the 48 pre-registered settings there with
maker 0 %, choose the best development PnL per latency, evaluate it once on the test days with
maker 0 % and 0.01 %. Reserve first: ``poetry run python -I scripts/reserve_mm_as_ofi.py``.

Run: <hftbacktest venv>/bin/python -I research/hft/run_mm_as_ofi.py [--spot SESSION [--lead]]
Output: research/experiments/mm_as_ofi_results.json (or mm_spot_mexc_results.json, or
mm_leadlag_okx_results.json with --lead: the OKX lead grid of H-MM_LEADLAG_OKX, lead series from
scripts/convert_okx_lead.py).
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from multiprocessing import Pool
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))  # run with python -I: no implicit script dir
from mm_as_ofi import ROOT, Calibration, Instrument, calibrate, metrics, run
from mm_plan import FUTURES_DEV, FUTURES_TEST, GRID, LEAD_GRID, LEAD_HALF_LIFE_S, MAKER_SCENARIOS

FUTURES = Instrument("BTC_USDT", 0.1, 1.0, 0.0001, 1.0, 10, 12, 30.0, 0.0004)


def spot_instrument(symbol: str) -> Instrument:
    # 0.0001 BTC or 0.003 ETH per quote (about 8-10 USD, as the futures contract); lot 1e-6.
    # The spot mid moves by many 0.01 ticks every 10 ms: requoting on every tick of difference
    # hits the guard's 50 quotes/s limit, so a quote is kept while within a quarter of the
    # half spread of its target (chosen on the first development half hour, before reserving)
    order = 0.0001 if symbol == "BTCUSDT" else 0.003
    return Instrument(symbol, 0.01, 0.000001, 1.0, order, 10, 12, 30.0, 0.0005, 0.25)


# spot recordings: the 5 ms settings read the co-located feed, the 400 ms ones the feed recorded
# here (see convert_mexc_spot.py); futures paths have no {feed} field
SPOT_FEED = {5: "colo", 400: "recorded"}


def _job(args: tuple[str, Instrument, dict[str, float], dict[str, float], float]) -> dict[str, float]:
    path, inst, cal, setting, maker = args
    feed = SPOT_FEED.get(int(setting["latency_ms"]), "")
    path = path.format(feed=feed)
    if "lead_weight" in setting:  # H-MM_LEADLAG_OKX: OKX mid as received on the same feed clock
        lead_file = (
            Path(path).parent.parent.parent
            / "okx_spot"
            / Path(path).parent.name
            / f"{inst.name}_lead_{feed}.npz"
        )
        with np.load(lead_file) as z:
            lead = (z["t"], z["m"])
        res = run(
            Path(path),
            inst,
            Calibration(**cal),
            maker=maker,
            gamma=setting["gamma"],
            ofi_weight=0.0,
            pull=0,
            latency_ms=setting["latency_ms"],
            lead=lead,
            lead_weight=setting["lead_weight"],
            pull_threshold=setting["pull_threshold"],
            lead_half_life_s=LEAD_HALF_LIFE_S,
        )
    else:
        res = run(Path(path), inst, Calibration(**cal), maker=maker, **setting)
    return metrics(res, inst, inst.tick)


def evaluate(
    inst: Instrument, dev: list[Path], test: list[Path], workers: int, grid: list[dict[str, float]] = GRID
) -> dict[str, object]:
    cal = calibrate([Path(str(p).format(feed="colo")) for p in dev], inst)
    print("calibration", asdict(cal), flush=True)
    c = asdict(cal)
    jobs = [(str(p), inst, c, s, MAKER_SCENARIOS[0]) for s in grid for p in dev]
    with Pool(workers) as pool:
        out = pool.map(_job, jobs, chunksize=1)
    rows = []
    for i, s in enumerate(grid):
        days = {p.stem.replace("_{feed}", ""): out[i * len(dev) + j] for j, p in enumerate(dev)}
        row = {**s, "dev": days, "dev_net": round(sum(d["net"] for d in days.values()), 6)}
        rows.append(row)
        print(json.dumps(row), flush=True)
    chosen = {}
    for lat in sorted({s["latency_ms"] for s in grid}):
        best = max((r for r in rows if r["latency_ms"] == lat), key=lambda r: r["dev_net"])
        setting = {k: best[k] for k in grid[0]}
        tjobs = [(str(p), inst, c, setting, m) for m in MAKER_SCENARIOS for p in test]
        with Pool(workers) as pool:
            tout = pool.map(_job, tjobs, chunksize=1)
        test_rows = {}
        for k, m in enumerate(MAKER_SCENARIOS):
            days = {p.stem.replace("_{feed}", ""): tout[k * len(test) + j] for j, p in enumerate(test)}
            test_rows[f"maker_{m}"] = {"days": days, "net": round(sum(d["net"] for d in days.values()), 6)}
        chosen[str(lat)] = {**setting, "dev_net": best["dev_net"], "test": test_rows}
        print("chosen", lat, json.dumps(chosen[str(lat)]), flush=True)
    return {"instrument": asdict(inst), "calibration": c, "grid": rows, "chosen": chosen}


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--spot", help="recording session converted by convert_mexc_spot.py")
    p.add_argument("--lead", action="store_true", help="H-MM_LEADLAG_OKX grid (needs --spot)")
    p.add_argument("--workers", type=int, default=3)
    a = p.parse_args()
    if a.spot is None:
        cache = ROOT / "data/external/hbt"
        dev = [cache / f"mexc_btc_usdt_{d}.npz" for d in FUTURES_DEV]
        test = [cache / f"mexc_btc_usdt_{d}.npz" for d in FUTURES_TEST]
        result = {"hypothesis": "H-MM_AS_OFI", "BTC_USDT": evaluate(FUTURES, dev, test, a.workers)}
        out = ROOT / "research/experiments/mm_as_ofi_results.json"
    else:
        base = ROOT / "data/external/hbt/mexc_spot" / a.spot
        hyp = "H-MM_LEADLAG_OKX" if a.lead else "H-MM_SPOT_MEXC"
        result = {"hypothesis": hyp, "session": a.spot}
        for sym in ("BTCUSDT", "ETHUSDT"):
            # segments of each half (a reconnection starts a new one), each replayed flat
            dev, test = (
                [
                    Path(str(f).replace("_colo.npz", "_{feed}.npz"))
                    for f in sorted(base.glob(f"{sym}_{w}_*_colo.npz"))
                ]
                for w in ("dev", "test")
            )
            grid = LEAD_GRID if a.lead else GRID
            result[sym] = evaluate(spot_instrument(sym), dev, test, a.workers, grid)
        name = "mm_leadlag_okx_results.json" if a.lead else "mm_spot_mexc_results.json"
        out = ROOT / "research/experiments" / name
    out.write_text(json.dumps(result, indent=1) + "\n")
    print("written", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
