"""Lead-venue series for H-MM_LEADLAG_OKX from a ``scripts/record_okx_spot.py`` recording.

Writes ``data/external/hbt/okx_spot/<session>/<SYMBOL>_lead_{recorded,colo}.npz`` (arrays ``t``
in ns and ``m``, the OKX mid) and the digests and counts to
``research/data_manifests/okx_spot_<session>.json``. ``recorded``: receipt time on this host;
``colo``: OKX time + 2.5 ms, the convention of the MEXC ``colo`` feed.

Run: poetry run python -I scripts/convert_okx_lead.py --session 20261023b
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dualquant.data.okx_spot import lead_series, read_bbo  # noqa: E402

FEEDS = {"recorded": None, "colo": 2_500_000}  # feed -> venue-time delay in ns


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--session", required=True)
    a = p.parse_args()
    frames = ROOT / "data/external/okx_spot" / a.session / "frames.bin"
    out = ROOT / "data/external/hbt/okx_spot" / a.session
    out.mkdir(parents=True, exist_ok=True)
    stats = {}
    for inst, series in read_bbo(frames).items():
        sym = inst.replace("-", "")
        for feed, delay in FEEDS.items():
            t, m = lead_series(series, delay)
            np.savez_compressed(out / f"{sym}_lead_{feed}.npz", t=t, m=m)
        lat = (np.asarray(series.recv_ns) - np.asarray(series.ts_ms) * 1_000_000) / 1e6
        stats[sym] = {
            "pushes": len(series.recv_ns),
            "dropped": series.dropped,
            "seq_backwards": series.seq_backwards,
            "receipt_minus_venue_ms_p50": round(float(np.median(lat)), 1),
        }
        print(sym, stats[sym])
    h = hashlib.sha256()
    with frames.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    manifest = {"session": a.session, "frames_sha256": h.hexdigest(), "feeds": FEEDS, "stats": stats}
    path = ROOT / f"research/data_manifests/okx_spot_{a.session}.json"
    path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
