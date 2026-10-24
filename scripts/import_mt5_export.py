"""Turn a ``exporter_mt5.py`` artefact (Roi's Alpha Matrix repository, Tickmill demo account,
GitHub Actions ``export_mt5.yml``) into the day files ``dualquant.data.xau_ticks.read_mt5_dir``
reads.

The artefact's ``<SYMBOL>_ticks_14j.csv.gz`` keeps MT5's server time. The offset is MEASURED,
not assumed: on every weekday the longest pause is the metals daily break, which ends when CME
Globex reopens at 18:00 New York time (22:00 UTC under US daylight time, 23:00 otherwise). The
script requires the same reopening hour on every day of the file and refuses otherwise.

Run: poetry run python -I scripts/import_mt5_export.py data/external/tickmill_mt5/export-mt5-20
Output: data/external/xau_mt5/<company>_<artefact>/ (ignored by git: the quotes belong to the
broker and to the account holder).
"""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import io
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import UTC, datetime
from itertools import pairwise
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
NEW_YORK = ZoneInfo("America/New_York")
H = 3_600_000


def reopen_utc_hour(day_ms: int) -> int:
    """UTC hour of the 18:00 New York reopening on that UTC day."""
    d = datetime.fromtimestamp(day_ms / 1000, UTC)
    ny = datetime(d.year, d.month, d.day, 18, tzinfo=NEW_YORK)
    return ny.astimezone(UTC).hour


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("artefact", type=Path)
    p.add_argument("--symbol", default="XAUUSD")
    a = p.parse_args()
    man = json.loads((a.artefact / "manifeste.json").read_text(encoding="utf-8"))
    src = a.artefact / f"{a.symbol}_ticks_14j.csv.gz"
    digest = hashlib.sha256(src.read_bytes()).hexdigest()
    if man["fichiers"].get(src.name) != digest:
        raise SystemExit(f"{src}: SHA-256 differs from the artefact manifest")
    if man["compte"]["type"] != "DEMO":
        raise SystemExit("refused: not a demo-account export")
    with gzip.open(src, "rt", encoding="utf-8", newline="") as f:
        rows = [(int(r["time_msc"]), r["bid"], r["ask"], r["flags"]) for r in csv.DictReader(f)]
    # daily break: every pause over 30 min ends at a reopening (weekdays and Sunday evening)
    offsets: Counter[int] = Counter()
    for (t0, *_), (t1, *_) in pairwise(rows):
        if t1 - t0 > H // 2:
            server_hour = round((t1 % (24 * H)) / H)
            offsets[(server_hour - reopen_utc_hour(t1 - 3 * H)) % 24] += 1
    if len(offsets) != 1:
        raise SystemExit(f"daily break does not give one server offset: {dict(offsets)}")
    offset = next(iter(offsets))
    name = f"{re.sub(r'[^A-Za-z0-9]+', '-', man['compte']['societe']).strip('-')}_{a.artefact.name}"
    out = ROOT / "data/external/xau_mt5" / name
    out.mkdir(parents=True, exist_ok=True)
    days: dict[str, list[tuple[int, str, str, str]]] = defaultdict(list)
    for r in rows:
        days[datetime.fromtimestamp(r[0] / 1000, UTC).strftime("%Y%m%d")].append(r)
    files = {}
    for day, rs in sorted(days.items()):
        buf = io.StringIO()
        w = csv.writer(buf, lineterminator="\n")
        w.writerow(["time_msc", "bid", "ask", "flags"])
        w.writerows(rs)
        raw = gzip.compress(buf.getvalue().encode(), mtime=0)
        fname = f"{a.symbol}_{day}.csv.gz"
        (out / fname).write_bytes(raw)
        files[fname] = {"ticks": len(rs), "sha256": hashlib.sha256(raw).hexdigest()}
    manifest = {
        "provider": "MetaTrader 5 terminal (exporter_mt5.py, Alpha Matrix repository)",
        "company": man["compte"]["societe"],
        "server": "demo (name not recorded by the exporter)",
        "account": "demo",
        "symbol": a.symbol,
        "contract_size": man["symboles"][a.symbol]["fiche"]["trade_contract_size"],
        "server_offset_hours": offset,
        "offset_source": f"daily break vs 18:00 New York reopening, {sum(offsets.values())} days agree",
        "source_artefact": a.artefact.name,
        "source_sha256": digest,
        "exported_at": man["genere_le"],
        "tool": "scripts/import_mt5_export.py",
        "files": files,
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8")
    print(out, "offset", offset, "days", len(files), "ticks", len(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
