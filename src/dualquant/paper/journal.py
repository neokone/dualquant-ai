"""Append-only, hash-chained session journal for paper/shadow runs (spec §14, §23 Phase 8).

Every line carries the SHA-256 of the previous line, so an edited, reordered or deleted inner
line is detected on open. A crash can leave a torn last line that was never confirmed by
``fsync``: it is moved to a sidecar file, the journal is cut back to the last complete line and
the repair itself is journaled. Truncation of whole lines at the tail is only detectable against
a published ``head`` digest.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from dualquant.common.errors import StorageError

GENESIS = "0" * 64


def _digest(line: str) -> str:
    return hashlib.sha256(line.encode("utf-8")).hexdigest()


class Journal:
    """Single-writer journal: an exclusive lock is held from open to ``close``."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._records: list[dict[str, Any]] = []
        self._head = GENESIS
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = path.with_name(path.name + ".lock").open("a")
        try:
            fcntl.flock(self._lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            self._lock.close()
            raise StorageError("JOURNAL_LOCKED", f"{path} is open in another process") from exc
        try:
            torn = self._load()
        except BaseException:
            self.close()
            raise
        if torn is not None:
            stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%f")
            sidecar = path.with_name(f"{path.name}.torn-{stamp}")
            sidecar.write_bytes(torn)
            self.append("JOURNAL_REPAIRED", {"torn_bytes": len(torn), "sidecar": sidecar.name})

    def _load(self) -> bytes | None:
        if not self.path.exists():
            return None
        data = self.path.read_bytes()
        torn: bytes | None = None
        if data and not data.endswith(b"\n"):
            cut = data.rfind(b"\n") + 1
            torn, data = data[cut:], data[:cut]
            with self.path.open("r+b") as fh:
                fh.truncate(cut)
                fh.flush()
                os.fsync(fh.fileno())
        prev = GENESIS
        for n, line in enumerate(data.decode("utf-8").splitlines(), 1):
            try:
                raw = json.loads(line)
            except json.JSONDecodeError as exc:
                raise StorageError("JOURNAL_CORRUPT", f"{self.path}:{n}: {exc}") from exc
            if not isinstance(raw, dict) or raw.pop("prev", None) != prev:
                raise StorageError("JOURNAL_TAMPERED", f"{self.path}:{n}: hash chain broken")
            self._records.append(raw)
            prev = _digest(line)
        self._head = prev
        return torn

    def close(self) -> None:
        if not self._lock.closed:
            fcntl.flock(self._lock.fileno(), fcntl.LOCK_UN)
            self._lock.close()

    def __enter__(self) -> Journal:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    @property
    def head(self) -> str:
        return self._head

    def __len__(self) -> int:
        return len(self._records)

    def records(self, kind: str | None = None) -> Iterator[dict[str, Any]]:
        return (r for r in self._records if kind is None or r["kind"] == kind)

    def append(self, kind: str, body: dict[str, Any]) -> dict[str, Any]:
        if self._lock.closed:
            raise StorageError("JOURNAL_CLOSED", f"{self.path} is closed")
        record = {"kind": kind, "seq": len(self._records), "body": body}
        line = json.dumps({**record, "prev": self._head}, sort_keys=True, separators=(",", ":"))
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        # round-trip through JSON so in-memory records equal what a later open will read
        stored: dict[str, Any] = json.loads(line)
        stored.pop("prev")
        self._records.append(stored)
        self._head = _digest(line)
        return stored
