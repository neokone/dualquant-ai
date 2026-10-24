"""Maintenance of the platform data (docs/OPERATIONS.md): backup, restore check, KEK rotation, audit.

    poetry run python scripts/platform_admin.py backup --data D --keyring K --dest /backups/2026-10-24
    poetry run python scripts/platform_admin.py verify-backup --keyring K --src /backups/2026-10-24
    poetry run python scripts/platform_admin.py rotate-kek --data D --keyring K [--retire-old]
    poetry run python scripts/platform_admin.py verify-audit --data D

``backup`` writes consistent copies of ``platform.db`` (SQLite online backup, safe while the server
runs) and of the vault (ciphertext only). The keyring is never copied next to them: keep its own
backup offline, elsewhere. ``verify-backup`` restores both copies in a temporary directory, re-hashes
the audit trail and unseals every secret. Each command prints one JSON line and exits non-zero on
any failure.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import tempfile
from pathlib import Path
from typing import Any

from dualquant.common.errors import DualQuantError
from dualquant.platform.db import PlatformDB
from dualquant.platform.vault import LocalKeyring, SecretVault

SERVICE = "platform-admin"


def backup(data: Path, keyring: Path, dest: Path) -> dict[str, Any]:
    dest.mkdir(parents=True, exist_ok=False)  # never overwrite an earlier backup
    src = sqlite3.connect(data / "platform.db")
    out = sqlite3.connect(dest / "platform.db")
    with out:
        src.backup(out)
    src.close()
    out.close()
    (dest / "platform.db").chmod(0o600)
    vault = SecretVault(data / "vault" / "vault.db", LocalKeyring(keyring))
    try:
        vault.backup(dest / "vault.db")
    finally:
        vault.close()
    return {"dest": str(dest), "files": sorted(p.name for p in dest.iterdir())}


def verify_backup(keyring: Path, src: Path) -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        copy = work / "platform.db"
        copy.write_bytes((src / "platform.db").read_bytes())
        db = PlatformDB(copy)
        try:
            audit_rows = db.verify_audit()
            tenants = db.one("SELECT COUNT(*) AS n FROM tenants")
        finally:
            db.close()
        secrets_opened = SecretVault.verify_restore(src / "vault.db", LocalKeyring(keyring), work)
    return {
        "audit_rows": audit_rows,
        "tenants": 0 if tenants is None else int(tenants["n"]),
        "secrets_opened": secrets_opened,
    }


def rotate_kek(data: Path, keyring: Path, *, retire_old: bool) -> dict[str, Any]:
    kr = LocalKeyring(keyring)
    old = kr.current_key_id()
    new = kr.rotate()
    vault = SecretVault(data / "vault" / "vault.db", kr)
    try:
        rewrapped = vault.rewrap(service=SERVICE)
        in_use = vault.kek_ids_in_use()
    finally:
        vault.close()
    if retire_old:
        if old in in_use:
            raise DualQuantError("KEK_STILL_USED", f"{old} still wraps data keys")
        kr.retire(old)
    return {"old": old, "new": new, "rewrapped": rewrapped, "retired": retire_old}


def verify_audit(data: Path) -> dict[str, Any]:
    db = PlatformDB(data / "platform.db")
    try:
        return {"audit_rows": db.verify_audit()}
    finally:
        db.close()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("backup")
    b.add_argument("--data", type=Path, required=True)
    b.add_argument("--keyring", type=Path, required=True)
    b.add_argument("--dest", type=Path, required=True)
    v = sub.add_parser("verify-backup")
    v.add_argument("--keyring", type=Path, required=True)
    v.add_argument("--src", type=Path, required=True)
    r = sub.add_parser("rotate-kek")
    r.add_argument("--data", type=Path, required=True)
    r.add_argument("--keyring", type=Path, required=True)
    r.add_argument("--retire-old", action="store_true")
    a = sub.add_parser("verify-audit")
    a.add_argument("--data", type=Path, required=True)
    args = ap.parse_args()
    try:
        if args.cmd == "backup":
            out = backup(args.data, args.keyring, args.dest)
        elif args.cmd == "verify-backup":
            out = verify_backup(args.keyring, args.src)
        elif args.cmd == "rotate-kek":
            out = rotate_kek(args.data, args.keyring, retire_old=args.retire_old)
        else:
            out = verify_audit(args.data)
    except (DualQuantError, OSError, sqlite3.Error) as exc:
        print(json.dumps({"ok": False, "error": type(exc).__name__, "detail": str(exc)[:300]}))
        return 1
    print(json.dumps({"ok": True, **out}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
