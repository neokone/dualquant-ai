"""Technology-independent market data store contract and its ArcticDB implementation (spec §8).

Guarantees provided by ``ArcticMarketDataStore`` and covered by tests:
- schema and quality validated before any write; critical findings refuse the write;
- idempotent writes: re-writing identical content creates no new version;
- append only strictly after the last stored timestamp (no silent overwrite of history);
- verification after write: content is read back and its hash compared;
- every version keeps its metadata (provenance, synthetic flag, content hash);
- named snapshots for reproducible experiments.

Backend limits (ArcticDB 6.28, LMDB): a single writer per symbol is assumed; concurrent writers
to the same symbol are not coordinated here. Backups are file-level copies of the LMDB root
taken while no writer is active.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Protocol

import arcticdb as adb
import pandas as pd

from dualquant.common.errors import StorageError
from dualquant.data.quality import QualityReport, check_bars

_DATASET_RE = re.compile(r"^[A-Z0-9][A-Z0-9_.\-]{2,127}$")


@dataclass(frozen=True, slots=True)
class DatasetMetadata:
    engine_id: str
    instrument_id: str
    provider: str
    source_version: str
    granularity: str
    synthetic: bool
    schema_version: str = "1.0.0"


@dataclass(frozen=True, slots=True)
class WriteReceipt:
    dataset_id: str
    version: int
    rows_written: int
    content_hash: str
    idempotent_noop: bool
    quality: QualityReport


@dataclass(frozen=True, slots=True)
class IntegrityReport:
    dataset_id: str
    version: int
    expected_hash: str
    actual_hash: str

    @property
    def ok(self) -> bool:
        return self.expected_hash == self.actual_hash


class MarketDataStore(Protocol):
    def write_batch(
        self, dataset_id: str, frame: pd.DataFrame, metadata: DatasetMetadata
    ) -> WriteReceipt: ...
    def append_batch(self, dataset_id: str, frame: pd.DataFrame) -> WriteReceipt: ...
    def read_range(
        self, dataset_id: str, start: pd.Timestamp, end: pd.Timestamp, version: int | str | None = None
    ) -> pd.DataFrame: ...
    def list_datasets(self) -> list[str]: ...
    def get_metadata(self, dataset_id: str, version: int | str | None = None) -> dict[str, Any]: ...
    def verify_integrity(self, dataset_id: str) -> IntegrityReport: ...
    def snapshot(self, name: str) -> None: ...
    def health_check(self) -> bool: ...


def content_hash(frame: pd.DataFrame) -> str:
    h = hashlib.sha256()
    h.update(repr(list(frame.columns)).encode())
    h.update(repr([str(t) for t in frame.dtypes]).encode())
    h.update(pd.util.hash_pandas_object(frame, index=True).to_numpy().tobytes())
    return h.hexdigest()


class ArcticMarketDataStore:
    def __init__(self, root: Path, library: str, expected_freq: pd.Timedelta) -> None:
        root.mkdir(parents=True, exist_ok=True)
        self._root = root
        self._freq = expected_freq
        try:
            self._arctic = adb.Arctic(f"lmdb://{root.resolve()}")
            self._lib = self._arctic.get_library(library, create_if_missing=True)
        except Exception as exc:
            raise StorageError("STORE_INIT_FAILED", f"cannot open ArcticDB at {root}: {exc}") from exc

    # -- helpers -----------------------------------------------------------------------------
    def _validate(self, dataset_id: str, frame: pd.DataFrame) -> QualityReport:
        if not _DATASET_RE.fullmatch(dataset_id):
            raise StorageError("INVALID_DATASET_ID", f"invalid dataset id {dataset_id!r}")
        report = check_bars(frame, self._freq)
        if not report.passed:
            raise StorageError(
                "QUALITY_REJECTED", f"{dataset_id}: critical findings {sorted(report.codes())}"
            )
        return report

    def _exists(self, dataset_id: str) -> bool:
        return bool(self._lib.has_symbol(dataset_id))

    def _require(self, dataset_id: str) -> None:
        if not self._exists(dataset_id):
            raise StorageError("DATASET_NOT_FOUND", f"unknown dataset {dataset_id}")

    def _verify_after_write(self, dataset_id: str, version: int, expected: str) -> None:
        stored = self._lib.read(dataset_id, as_of=version).data
        actual = content_hash(stored)
        if actual != expected:
            raise StorageError("POST_WRITE_MISMATCH", f"{dataset_id} v{version}: hash {actual} != {expected}")

    # -- contract ----------------------------------------------------------------------------
    def write_batch(self, dataset_id: str, frame: pd.DataFrame, metadata: DatasetMetadata) -> WriteReceipt:
        report = self._validate(dataset_id, frame)
        if bool(frame.attrs.get("synthetic", False)) and not metadata.synthetic:
            raise StorageError("SYNTHETIC_MISLABELED", "synthetic frame written without synthetic=True")
        digest = content_hash(frame)
        if self._exists(dataset_id):
            current = self._lib.read_metadata(dataset_id)
            meta = current.metadata or {}
            if meta.get("content_hash") == digest and meta.get("dataset") == asdict(metadata):
                return WriteReceipt(dataset_id, current.version, 0, digest, True, report)
        try:
            item = self._lib.write(
                dataset_id,
                frame,
                metadata={"dataset": asdict(metadata), "content_hash": digest},
                prune_previous_versions=False,
            )
        except Exception as exc:
            raise StorageError("WRITE_FAILED", f"{dataset_id}: {exc}") from exc
        self._verify_after_write(dataset_id, item.version, digest)
        return WriteReceipt(dataset_id, item.version, len(frame), digest, False, report)

    def append_batch(self, dataset_id: str, frame: pd.DataFrame) -> WriteReceipt:
        self._require(dataset_id)
        report = self._validate(dataset_id, frame)
        existing = self._lib.read(dataset_id)
        meta = existing.metadata or {}
        last = existing.data.index.max()
        if frame.index.min() <= last:
            raise StorageError(
                "APPEND_OVERLAP", f"{dataset_id}: append starts at {frame.index.min()} <= {last}"
            )
        if list(frame.columns) != list(existing.data.columns):
            raise StorageError("SCHEMA_CHANGE", f"{dataset_id}: column change refused on append")
        combined = pd.concat([existing.data, frame])
        full_report = check_bars(combined, self._freq)
        if not full_report.passed:
            raise StorageError(
                "QUALITY_REJECTED", f"{dataset_id}: combined data {sorted(full_report.codes())}"
            )
        digest = content_hash(combined)
        try:
            self._lib.append(dataset_id, frame, prune_previous_versions=False)
            item = self._lib.write_metadata(dataset_id, {**meta, "content_hash": digest})
        except Exception as exc:
            raise StorageError("APPEND_FAILED", f"{dataset_id}: {exc}") from exc
        self._verify_after_write(dataset_id, item.version, digest)
        return WriteReceipt(dataset_id, item.version, len(frame), digest, False, report)

    def read_range(
        self, dataset_id: str, start: pd.Timestamp, end: pd.Timestamp, version: int | str | None = None
    ) -> pd.DataFrame:
        self._require(dataset_id)
        if start.tzinfo is None or end.tzinfo is None:
            raise StorageError("NAIVE_TIMESTAMP", "read_range requires tz-aware UTC bounds")
        if end < start:
            raise StorageError("INVALID_RANGE", f"end {end} before start {start}")
        try:
            item = self._lib.read(dataset_id, as_of=version, date_range=(start, end))
        except Exception as exc:
            raise StorageError("READ_FAILED", f"{dataset_id}: {exc}") from exc
        frame: pd.DataFrame = item.data
        frame.attrs["dataset_id"] = dataset_id
        frame.attrs["version"] = item.version
        frame.attrs["synthetic"] = bool((item.metadata or {}).get("dataset", {}).get("synthetic", False))
        return frame

    def list_datasets(self) -> list[str]:
        return sorted(self._lib.list_symbols())

    def get_metadata(self, dataset_id: str, version: int | str | None = None) -> dict[str, Any]:
        self._require(dataset_id)
        item = self._lib.read_metadata(dataset_id, as_of=version)
        return {"version": item.version, **(item.metadata or {})}

    def verify_integrity(self, dataset_id: str) -> IntegrityReport:
        self._require(dataset_id)
        item = self._lib.read(dataset_id)
        expected = str((item.metadata or {}).get("content_hash", ""))
        return IntegrityReport(dataset_id, item.version, expected, content_hash(item.data))

    def snapshot(self, name: str) -> None:
        if not _DATASET_RE.fullmatch(name):
            raise StorageError("INVALID_SNAPSHOT_NAME", f"invalid snapshot name {name!r}")
        if name in self._lib.list_snapshots():
            raise StorageError("SNAPSHOT_EXISTS", f"snapshot {name} already exists; snapshots are immutable")
        self._lib.snapshot(name)

    def health_check(self) -> bool:
        try:
            self._lib.list_symbols()
        except Exception:
            return False
        return True
