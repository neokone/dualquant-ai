"""Guarded files: research code may not alter risk guards or their tests (spec §12.3, §23 Phase 6).

``config/guarded_files.sha256`` pins the SHA-256 of every protected file. A research run refuses
to start when any of them differs, and CI fails on a mismatch. Changing a guarded file therefore
requires an explicit, reviewed update of the manifest in the same pull request.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from dualquant.common.errors import ConfigurationError

MANIFEST = "config/guarded_files.sha256"


def file_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_manifest(root: Path) -> dict[str, str]:
    path = root / MANIFEST
    if not path.exists():
        raise ConfigurationError("GUARD_MANIFEST_MISSING", str(path))
    out: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        digest, rel = line.split(maxsplit=1)
        out[rel.strip()] = digest
    if not out:
        raise ConfigurationError("GUARD_MANIFEST_EMPTY", str(path))
    return out


def guard_mismatches(root: Path) -> list[str]:
    problems = []
    for rel, digest in sorted(read_manifest(root).items()):
        target = root / rel
        if not target.is_file():
            problems.append(f"{rel}: missing")
        elif file_digest(target) != digest:
            problems.append(f"{rel}: modified")
    return problems


def require_guards_intact(root: Path) -> None:
    problems = guard_mismatches(root)
    if problems:
        raise ConfigurationError("GUARDED_FILES_CHANGED", "; ".join(problems))
