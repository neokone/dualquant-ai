"""H-MM_LEADLAG_OKX_TOKYO phase A: the OKX-lead market maker on MEXC Spot, developed on every
window of the 2026-10-29 recordings and tested on every window of the 2026-10-30 one, on the
venue-time feed a Tokyo client receives (``colo``, venue time + 2.5 ms). The chosen 5 ms setting
is also replayed on the test with a placebo lead: the OKX mid of one hour earlier (rotated
inside each segment, so the placebo covers the same minutes as the rule).

Inputs: ``convert_mexc_spot.py`` and ``scripts/convert_okx_lead.py`` run on each session.
Run: <hftbacktest venv>/bin/python -I research/hft/run_leadlag_tokyo.py
Output: research/experiments/mm_leadlag_okx_tokyo_phase_a.json
"""

from __future__ import annotations

import json
import sys
from multiprocessing import Pool
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mm_as_ofi import ROOT, Calibration, metrics, run
from mm_plan import LEAD_GRID, LEAD_HALF_LIFE_S, MAKER_SCENARIOS
from run_mm_as_ofi import SPOT_FEED, evaluate, spot_instrument

DEV_SESSIONS = ("20261029T101857Z-local", "20261029T121838Z-local", "20261029T204924Z-local")
TEST_SESSIONS = ("20261030T034136Z-local",)
PLACEBO_SHIFT_NS = 3_600 * 1_000_000_000
HBT = ROOT / "data/external/hbt"


def windows(sym: str, sessions: tuple[str, ...]) -> list[Path]:
    """Every converted segment of the sessions, as a ``{feed}`` path template."""
    out = []
    for s in sessions:
        files = sorted((HBT / "mexc_spot" / s).glob(f"{sym}_*_colo.npz"))
        if not files:
            raise SystemExit(f"{sym}: session {s} not converted")
        out += [Path(str(f).replace("_colo.npz", "_{feed}.npz")) for f in files]
    return out


def rotated(t: np.ndarray, m: np.ndarray, start: int, end: int) -> tuple[np.ndarray, np.ndarray]:
    """Placebo lead over [start, end): at each time, the mid in force one hour earlier, the
    first hour taking the segment's last hour (no look-ahead into the rule's own moves)."""
    span = end - start
    src = start + (t - start - PLACEBO_SHIFT_NS) % span
    idx = np.maximum(np.searchsorted(t, src, side="right") - 1, 0)
    return t, m[idx]


def _placebo(args: tuple[str, object, dict[str, float], dict[str, float], float]) -> dict[str, float]:
    path, inst, cal, setting, maker = args
    feed = SPOT_FEED[int(setting["latency_ms"])]
    p = Path(path.format(feed=feed))
    with np.load(HBT / "okx_spot" / p.parent.name / f"{inst.name}_lead_{feed}.npz") as z:
        t, m = z["t"], z["m"]
    with np.load(p) as z:
        ev = z["data"]
    lead = rotated(t, m, int(ev["local_ts"].min()), int(ev["local_ts"].max()) + 1)
    res = run(
        p,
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
    return metrics(res, inst, inst.tick)


def main() -> int:
    result: dict[str, object] = {
        "hypothesis": "H-MM_LEADLAG_OKX_TOKYO",
        "phase": "A",
        "dev_sessions": DEV_SESSIONS,
        "test_sessions": TEST_SESSIONS,
    }
    failed = []
    for sym in ("BTCUSDT", "ETHUSDT"):
        inst = spot_instrument(sym)
        dev, test = windows(sym, DEV_SESSIONS), windows(sym, TEST_SESSIONS)
        r = evaluate(inst, dev, test, 3, LEAD_GRID)
        chosen = r["chosen"]["5"]
        setting = {k: chosen[k] for k in LEAD_GRID[0]}
        with Pool(3) as pool:
            jobs = [(str(p), inst, r["calibration"], setting, MAKER_SCENARIOS[0]) for p in test]
            out = pool.map(_placebo, jobs)
        placebo_net = round(sum(d["net"] for d in out), 6)
        r["placebo_5ms"] = {"days": {p.stem: d for p, d in zip(test, out, strict=True)}, "net": placebo_net}
        rule = chosen["test"][f"maker_{MAKER_SCENARIOS[0]}"]
        sharpe = [d["sharpe_per_minute"] for d in rule["days"].values()]
        if rule["net"] <= 0 or min(sharpe) <= 0 or placebo_net >= rule["net"]:
            failed.append(sym)
        result[sym] = r
        print(sym, "test net", rule["net"], "placebo", placebo_net, flush=True)
    result["verdict_phase_a"] = "REJECTED" if failed else "PASSES_PHASE_A"
    result["failed_assets"] = failed
    out = ROOT / "research/experiments/mm_leadlag_okx_tokyo_phase_a.json"
    out.write_text(json.dumps(result, indent=1, default=str) + "\n")
    print("verdict", result["verdict_phase_a"], "written", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
