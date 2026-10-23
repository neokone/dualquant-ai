"""Turn a MEXC Spot recording into hftbacktest event files for H-MM_SPOT_MEXC.

Rebuilds the book by version (``dualquant.data.mexc_spot``), writes Tardis-layout CSV for the
development half and the test half of the recording, converts them with hftbacktest's Tardis
converter and deletes the CSV. Two feeds per window:
  * ``recorded``: local time = receipt on this host (about 120 ms behind the venue's sendTime);
  * ``colo``: local time = sendTime + 2.5 ms, a client hosted next to the venue (half of the
    5 ms round trip of the low-latency scenario). The 5 ms settings run on it, the 400 ms
    settings on ``recorded``.
The recording's digests and the rebuild statistics (gaps, snapshot checks, trade sides) go to
``research/data_manifests/mexc_spot_<session>.json``.

Run: <hftbacktest venv>/bin/python -I research/hft/convert_mexc_spot.py --session 20261023
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from hftbacktest.data.utils import tardis  # noqa: E402

from dualquant.data import mexc_spot  # noqa: E402

FEEDS = {"recorded": None, "colo": 2_500}  # feed name -> sendTime delay in microseconds


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--session", required=True)
    p.add_argument("--symbols", default="BTCUSDT,ETHUSDT")
    a = p.parse_args()
    src = ROOT / "data/external/mexc_spot" / a.session
    out = ROOT / "data/external/hbt/mexc_spot" / a.session
    csv = out / "csv"
    frames, snaps = src / "frames.bin", src / "snapshots.jsonl"
    symbols = a.symbols.split(",")
    first, last = mexc_spot.session_bounds(frames)
    windows = mexc_spot.split_windows(first, last)
    stats = {}
    for feed, delay in FEEDS.items():
        stats = mexc_spot.convert(frames, snaps, symbols, windows, out_dir=csv / feed, feed_delay_us=delay)
    for sym, st in stats.items():
        print(sym, mexc_spot.stats_dict(st), flush=True)
        if st.gaps or st.mismatched or st.crossed:
            # a resync inside a window would add a second snapshot block to its file, which the
            # Tardis converter cannot take; a mismatch or a crossed book means a wrong rebuild
            raise SystemExit(f"{sym}: rebuild not clean, see the statistics above")
    for feed in FEEDS:
        for sym in symbols:
            for w in windows:
                d = csv / feed
                inputs = [d / f"{sym}_{w.name}_trades.csv", d / f"{sym}_{w.name}_incremental_book_L2.csv"]
                tardis.convert(
                    [str(f) for f in inputs],
                    output_filename=str(out / f"{sym}_{w.name}_{feed}.npz"),
                    buffer_size=60_000_000,
                )
        for f in (csv / feed).iterdir():
            f.unlink()
        (csv / feed).rmdir()
    csv.rmdir()
    manifest = {
        "session": a.session,
        "source": "MEXC Spot public WebSocket (aggre.depth / aggre.deals, 10 ms) + REST depth",
        "files": {f.name: {"sha256": sha256(f), "bytes": f.stat().st_size} for f in (frames, snaps)},
        "feeds": FEEDS,
        "windows": [{"name": w.name, "start_ns": w.start_ns, "end_ns": w.end_ns} for w in windows],
        "rebuild": {sym: mexc_spot.stats_dict(st) for sym, st in stats.items()},
        "outputs": {f.name: sha256(f) for f in sorted(out.glob("*.npz"))},
    }
    path = ROOT / f"research/data_manifests/mexc_spot_{a.session}.json"
    path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
