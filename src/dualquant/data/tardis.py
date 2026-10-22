"""Tick-level historical market data from Tardis.dev, free days only (research input).

Tardis.dev serves the first day of each month of its normalised CSV datasets without an API key
(trades, incremental L2 book, 25-level snapshots, quotes, derivative ticker), for 60+ venues
including MEXC Futures, recorded from the venue's public WebSocket. Other days need a paid key:
this client never asks for them.

Licence (Tardis.dev terms of service, consulted 2026-10-22): the data may be stored and used for
internal research; it may not be redistributed. Files therefore live under ``data/external``
(ignored by git); only their SHA-256 manifest is committed, so a run can prove which bytes it
read and anyone with access can fetch the same files again.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path

from dualquant.common.errors import DataError

BASE = "https://datasets.tardis.dev/v1"
DATA_TYPES = ("trades", "incremental_book_L2", "book_snapshot_25", "quotes", "derivative_ticker")
USER_AGENT = "dualquant-research/1.0"


@dataclass(frozen=True, slots=True)
class TardisFile:
    exchange: str
    data_type: str
    day: str  # YYYY-MM-DD, always the first day of a month
    symbol: str
    path: str  # relative to the data root
    size: int
    sha256: str


def url_for(exchange: str, data_type: str, day: date, symbol: str) -> str:
    if day.day != 1:
        raise DataError("TARDIS_NOT_FREE", f"{day} is not the first day of a month (needs a paid key)")
    if data_type not in DATA_TYPES:
        raise DataError("TARDIS_DATA_TYPE", f"unknown data type {data_type}")
    return f"{BASE}/{exchange}/{data_type}/{day:%Y/%m/%d}/{symbol}.csv.gz"


def _digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _check_gzip(path: Path) -> None:
    """Read the whole member: a truncated download fails here, not in the research."""
    with gzip.open(path, "rb") as f:
        while f.read(1 << 22):
            pass


def fetch(
    exchange: str,
    data_type: str,
    day: date,
    symbol: str,
    root: Path,
    *,
    retries: int = 6,
    sleep: float = 5.0,
) -> TardisFile:
    """Download once (kept if already complete), verify the gzip stream, return its manifest row."""
    rel = Path(exchange) / data_type / f"{day:%Y-%m-%d}" / f"{symbol}.csv.gz"
    target = root / rel
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        part = target.with_suffix(".part")
        url = url_for(exchange, data_type, day, symbol)
        for attempt in range(retries):
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})  # noqa: S310
            try:
                with urllib.request.urlopen(req, timeout=120) as resp, part.open("wb") as out:  # noqa: S310 (fixed https base)
                    while chunk := resp.read(1 << 20):
                        out.write(chunk)
                break
            except urllib.error.HTTPError as exc:
                if exc.code in (401, 403, 404):  # not free, not recorded: never retried or bypassed
                    raise DataError("TARDIS_UNAVAILABLE", f"{url}: HTTP {exc.code}") from exc
                if attempt == retries - 1:
                    raise DataError("TARDIS_DOWNLOAD", f"{url}: HTTP {exc.code}") from exc
            except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
                if attempt == retries - 1:
                    raise DataError("TARDIS_DOWNLOAD", f"{url}: {exc}") from exc
            time.sleep(sleep * 2**attempt)  # 429 and 5xx: polite exponential backoff
        try:
            _check_gzip(part)
        except (OSError, EOFError) as exc:
            part.unlink(missing_ok=True)
            raise DataError("TARDIS_CORRUPT", f"{url}: {exc}") from exc
        part.replace(target)
    return TardisFile(
        exchange, data_type, f"{day:%Y-%m-%d}", symbol, rel.as_posix(), target.stat().st_size, _digest(target)
    )


def write_manifest(rows: list[TardisFile], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    body = {"source": BASE, "licence": "Tardis.dev terms: internal research, no redistribution"}
    body["files"] = [asdict(r) for r in sorted(rows, key=lambda r: r.path)]  # type: ignore[assignment]
    path.write_text(json.dumps(body, indent=1) + "\n", encoding="utf-8")


def verify_manifest(path: Path, root: Path) -> list[TardisFile]:
    """Every listed file must exist with the recorded digest (refuse silently changed inputs)."""
    rows = [TardisFile(**r) for r in json.loads(path.read_text(encoding="utf-8"))["files"]]
    for r in rows:
        f = root / r.path
        if not f.exists():
            raise DataError("TARDIS_MISSING", f"{r.path}: run scripts/fetch_tardis.py")
        if _digest(f) != r.sha256:
            raise DataError("TARDIS_DIGEST_MISMATCH", r.path)
    return rows
