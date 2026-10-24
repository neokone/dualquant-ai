"""Measure an MT5 export's server clock offset from its own ticks and record it in its manifest.

``scripts/export_mt5_ticks.py`` takes the offset from the newest tick of a symbol quoting at
export time; at a weekend that tick can be hours old (the Dukascopy export of 2026-10-24 read
-17 h from a stale AUS.IDX tick). This script applies the rule of ``scripts/import_mt5_export.py``
instead: every pause over 30 min ends at the 18:00 New York reopening of the metals (22:00 UTC
under US daylight time, 23:00 otherwise), so each pause gives one offset, and all of them must
agree or the script refuses. The manifest keeps the exporter's value as
``exported_offset_hours`` and gains ``source_sha256`` (SHA-256 of its sorted file digests).

Run: python scripts/measure_mt5_offset.py <export dir holding manifest.json>
"""

from __future__ import annotations

import csv
import gzip
import hashlib
import json
import sys
from collections import Counter
from itertools import pairwise
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from import_mt5_export import H, reopen_utc_hour


def main() -> int:
    directory = Path(sys.argv[1])
    path = directory / "manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    times: list[int] = []
    for name, meta in sorted(manifest["files"].items()):
        raw = (directory / name).read_bytes()
        if hashlib.sha256(raw).hexdigest() != meta["sha256"]:
            raise SystemExit(f"{name}: SHA-256 differs from the manifest")
        rows = csv.DictReader(gzip.decompress(raw).decode("utf-8").splitlines())
        times.extend(int(r["time_msc"]) for r in rows)
    offsets: Counter[int] = Counter()
    for t0, t1 in pairwise(times):
        if t1 - t0 > H // 2:
            server_hour = round((t1 % (24 * H)) / H)
            offsets[(server_hour - reopen_utc_hour(t1 - 3 * H)) % 24] += 1
    if len(offsets) != 1:
        raise SystemExit(f"pauses do not give one server offset: {dict(offsets)}")
    offset = next(iter(offsets))
    offset = offset - 24 if offset > 12 else offset
    manifest.setdefault("exported_offset_hours", manifest["server_offset_hours"])
    manifest.setdefault("exported_offset_source", manifest.get("offset_source"))
    manifest["server_offset_hours"] = offset
    manifest["offset_source"] = f"pauses vs 18:00 New York reopening, {sum(offsets.values())} agree"
    files = "".join(m["sha256"] for _, m in sorted(manifest["files"].items()))
    manifest.setdefault("source_sha256", hashlib.sha256(files.encode()).hexdigest())
    path.write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8")
    print(f"{directory}: offset {offset} h from {sum(offsets.values())} pauses, {len(times)} ticks")
    return 0


if __name__ == "__main__":
    sys.exit(main())
