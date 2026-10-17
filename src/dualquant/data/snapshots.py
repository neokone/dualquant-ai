"""Immutable raw data snapshots with a verifying manifest (spec §7, §8).

Venue history can disappear (MEXC keeps about 30 days of 1-minute bars), so every acquisition
is frozen as ``<name>.csv.gz`` plus ``<name>.manifest.json``. The manifest pins the file's
SHA-256, the frame's content hash, row count, time range, source and retrieval time. Reading a
snapshot verifies all of them and fails closed on any mismatch; an existing snapshot is never
overwritten with different content.
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
from pathlib import Path
from typing import Any

import pandas as pd

from dualquant.common.errors import DataError
from dualquant.database.store import content_hash

MANIFEST_SUFFIX = ".manifest.json"


def _csv_bytes(frame: pd.DataFrame) -> bytes:
    text = frame.to_csv(index=True, date_format="%Y-%m-%dT%H:%M:%S%z", lineterminator="\n")
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0) as gz:  # mtime=0: byte-reproducible
        gz.write(text.encode())
    return buf.getvalue()


def write_snapshot(frame: pd.DataFrame, directory: Path, name: str, meta: dict[str, Any]) -> Path:
    if frame.empty or not isinstance(frame.index, pd.DatetimeIndex) or str(frame.index.tz) != "UTC":
        raise DataError("SNAPSHOT_INVALID", "snapshot frames must be non-empty with a UTC index")
    if frame.attrs.get("synthetic", True):
        raise DataError("SNAPSHOT_SYNTHETIC", "only real, explicitly non-synthetic data is snapshotted")
    directory.mkdir(parents=True, exist_ok=True)
    data_path = directory / f"{name}.csv.gz"
    manifest_path = directory / f"{name}{MANIFEST_SUFFIX}"
    payload = _csv_bytes(frame)
    manifest = {
        "name": name,
        "file": data_path.name,
        "file_sha256": hashlib.sha256(payload).hexdigest(),
        "content_hash": content_hash(frame),
        "rows": len(frame),
        "columns": list(frame.columns),
        "index_name": frame.index.name,
        "first": frame.index[0].isoformat(),
        "last": frame.index[-1].isoformat(),
        "attrs": {k: v for k, v in sorted(frame.attrs.items()) if isinstance(v, str | int | float | bool)},
        **meta,
    }
    if manifest_path.exists():
        old = json.loads(manifest_path.read_text(encoding="utf-8"))
        if old.get("file_sha256") != manifest["file_sha256"]:
            raise DataError("SNAPSHOT_IMMUTABLE", f"{manifest_path} exists with different content")
        return manifest_path
    data_path.write_bytes(payload)
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return manifest_path


def read_snapshot(manifest_path: Path) -> pd.DataFrame:
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise DataError("SNAPSHOT_MANIFEST", f"{manifest_path}: {exc}") from exc
    data_path = manifest_path.parent / manifest["file"]
    payload = data_path.read_bytes()
    if hashlib.sha256(payload).hexdigest() != manifest["file_sha256"]:
        raise DataError("SNAPSHOT_TAMPERED", f"{data_path} does not match its manifest")
    frame = pd.read_csv(io.BytesIO(gzip.decompress(payload)), index_col=0)
    frame.index = pd.to_datetime(frame.index, utc=True, format="ISO8601").rename(manifest["index_name"])
    if len(frame) != manifest["rows"] or list(frame.columns) != manifest["columns"]:
        raise DataError("SNAPSHOT_SHAPE", f"{data_path}: rows/columns differ from the manifest")
    if content_hash(frame) != manifest["content_hash"]:
        raise DataError("SNAPSHOT_CONTENT", f"{data_path}: values differ from the manifest after parsing")
    frame.attrs.update(manifest["attrs"])
    frame.attrs["snapshot"] = manifest["name"]
    return frame


def latest_snapshot(directory: Path, prefix: str) -> Path:
    """Manifest of the snapshot with ``prefix`` whose data ends last (ties: newest retrieval)."""
    candidates = []
    for path in directory.glob(f"{prefix}*{MANIFEST_SUFFIX}"):
        manifest = json.loads(path.read_text(encoding="utf-8"))
        candidates.append((manifest["last"], manifest.get("retrieved_at", ""), path))
    if not candidates:
        raise DataError("SNAPSHOT_NOT_FOUND", f"no snapshot {prefix}* in {directory}")
    return max(candidates)[2]
