"""Secret vault with envelope encryption (spec §17.4, deliverable 26).

Each secret is sealed with its own random 256-bit data key (AES-256-GCM); the data key is sealed
with a key-encryption key (KEK) held by a :class:`Keyring`. The vault file holds only ciphertext,
the keyring holds only KEKs, and the business database holds only the opaque reference: reading
any one of the three alone reveals nothing. The associated data binds every ciphertext to its
reference, tenant, account and version, so a sealed blob copied onto another row does not open.

A secret leaves the vault only through :meth:`SecretVault.open` with a :class:`ServiceGrant` for
the exact tenant and account (an execution worker never gets "the last connected key"). Values are
:class:`SecretValue` objects whose ``repr`` and ``str`` are masked, so they do not end up in logs,
tracebacks or reports by accident.

``LocalKeyring`` keeps KEKs in a file readable by its owner only; production uses a managed KMS
behind the same protocol (see docs/architecture/PLATFORM.md).
"""

from __future__ import annotations

import base64
import json
import os
import secrets
import shutil
import sqlite3
import stat
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from dualquant.common.errors import SecurityError, StorageError

NONCE = 12
KEY_BYTES = 32


class SecretValue:
    """A secret string that never prints itself."""

    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        if not value:
            raise SecurityError("SECRET_EMPTY", "empty secret")
        self._value = value

    def reveal(self) -> str:
        return self._value

    def __repr__(self) -> str:
        return "SecretValue(***)"

    __str__ = __repr__

    def __eq__(self, other: object) -> bool:
        return isinstance(other, SecretValue) and secrets.compare_digest(self._value, other._value)

    def __hash__(self) -> int:
        return hash("SecretValue")

    def __reduce__(self) -> tuple[object, ...]:
        raise TypeError("SecretValue cannot be pickled")


@dataclass(frozen=True, slots=True)
class ServiceGrant:
    """Permission for one service identity to open the secrets of one tenant account."""

    service: str
    tenant_id: str
    account_id: str


class Keyring(Protocol):
    def current_key_id(self) -> str: ...

    def wrap(self, key_id: str, data_key: bytes, aad: bytes) -> bytes: ...

    def unwrap(self, key_id: str, blob: bytes, aad: bytes) -> bytes: ...


class LocalKeyring:
    """KEKs in a JSON file (``{"current": id, "keys": {id: base64}}``), mode 0600, outside the DB."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            self._write({"current": None, "keys": {}})
            self.rotate()
        mode = stat.S_IMODE(path.stat().st_mode)
        if mode & 0o077:
            raise SecurityError("KEYRING_PERMISSIONS", f"{path} must be readable by its owner only")
        self._doc = json.loads(path.read_text())

    def _write(self, doc: dict[str, object]) -> None:
        tmp = self.path.with_name(self.path.name + ".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(doc, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.path)
        self._doc = doc

    def rotate(self) -> str:
        """Add a new KEK and make it current; old KEKs stay for unwrapping until re-wrapped."""
        with self._lock:
            doc = json.loads(self.path.read_text())
            key_id = f"kek-{time.time_ns()}-{secrets.token_hex(4)}"
            doc["keys"][key_id] = base64.b64encode(secrets.token_bytes(KEY_BYTES)).decode()
            doc["current"] = key_id
            self._write(doc)
            return key_id

    def retire(self, key_id: str) -> None:
        with self._lock:
            doc = json.loads(self.path.read_text())
            if doc["current"] == key_id:
                raise SecurityError("KEYRING_RETIRE_CURRENT", "the current KEK cannot be retired")
            doc["keys"].pop(key_id, None)
            self._write(doc)

    def current_key_id(self) -> str:
        return str(self._doc["current"])

    def _key(self, key_id: str) -> bytes:
        keys = self._doc["keys"]
        if key_id not in keys:
            raise SecurityError("KEK_UNKNOWN", f"key {key_id} is not in the keyring")
        return base64.b64decode(keys[key_id])

    def wrap(self, key_id: str, data_key: bytes, aad: bytes) -> bytes:
        nonce = secrets.token_bytes(NONCE)
        return nonce + AESGCM(self._key(key_id)).encrypt(nonce, data_key, aad)

    def unwrap(self, key_id: str, blob: bytes, aad: bytes) -> bytes:
        try:
            return AESGCM(self._key(key_id)).decrypt(blob[:NONCE], blob[NONCE:], aad)
        except InvalidTag as exc:
            raise SecurityError("SECRET_UNSEAL", "data key does not unwrap") from exc


VAULT_SCHEMA = """
CREATE TABLE IF NOT EXISTS secrets (
    ref TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, account_id TEXT NOT NULL, kind TEXT NOT NULL,
    version INTEGER NOT NULL, kek_id TEXT NOT NULL, wrapped_key BLOB NOT NULL,
    ciphertext BLOB NOT NULL, created_ns INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS access_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT, at_ns INTEGER NOT NULL, ref TEXT NOT NULL,
    service TEXT NOT NULL, action TEXT NOT NULL, outcome TEXT NOT NULL
);
"""


class SecretVault:
    """Sealed secrets in their own SQLite file; every open, seal and destroy is logged (no values)."""

    def __init__(
        self,
        path: Path,
        keyring: Keyring,
        *,
        clock_ns: Callable[[], int] = time.time_ns,
    ) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self._keyring, self._clock_ns = keyring, clock_ns
        self._conn = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._lock = threading.Lock()
        with self._lock:
            self._conn.execute("PRAGMA journal_mode = WAL")
            self._conn.execute("PRAGMA synchronous = FULL")
            self._conn.executescript(VAULT_SCHEMA)
        os.chmod(path, 0o600)

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @staticmethod
    def _aad(ref: str, tenant_id: str, account_id: str, kind: str, version: int) -> bytes:
        return f"{ref}|{tenant_id}|{account_id}|{kind}|{version}".encode()

    def _log(self, ref: str, service: str, action: str, outcome: str) -> None:
        self._conn.execute(
            "INSERT INTO access_log (at_ns, ref, service, action, outcome) VALUES (?, ?, ?, ?, ?)",
            (self._clock_ns(), ref, service, action, outcome),
        )

    def seal(self, tenant_id: str, account_id: str, kind: str, value: SecretValue, *, service: str) -> str:
        """Store ``value`` and return its reference (the only thing the business DB keeps)."""
        if not isinstance(value, SecretValue):
            raise SecurityError("SECRET_TYPE", "only SecretValue objects can be sealed")
        ref = f"sec_{secrets.token_hex(16)}"
        version = 1
        aad = self._aad(ref, tenant_id, account_id, kind, version)
        data_key = AESGCM.generate_key(bit_length=256)
        nonce = secrets.token_bytes(NONCE)
        ciphertext = nonce + AESGCM(data_key).encrypt(nonce, value.reveal().encode(), aad)
        kek_id = self._keyring.current_key_id()
        wrapped = self._keyring.wrap(kek_id, data_key, aad)
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._conn.execute(
                    "INSERT INTO secrets VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        ref,
                        tenant_id,
                        account_id,
                        kind,
                        version,
                        kek_id,
                        wrapped,
                        ciphertext,
                        self._clock_ns(),
                    ),
                )
                self._log(ref, service, "SEAL", "OK")
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            self._conn.execute("COMMIT")
        return ref

    def open(self, ref: str, grant: ServiceGrant) -> SecretValue:
        with self._lock:
            row = self._conn.execute(
                "SELECT tenant_id, account_id, kind, version, kek_id, wrapped_key, ciphertext"
                " FROM secrets WHERE ref = ?",
                (ref,),
            ).fetchone()
            if row is None:
                self._log(ref, grant.service, "OPEN", "MISSING")
                raise SecurityError("SECRET_MISSING", "no such secret (destroyed or never sealed)")
            tenant_id, account_id, kind, version, kek_id, wrapped, ciphertext = row
            if (grant.tenant_id, grant.account_id) != (tenant_id, account_id):
                self._log(ref, grant.service, "OPEN", "DENIED")
                raise SecurityError("SECRET_GRANT", "grant does not cover this secret's account")
            aad = self._aad(ref, tenant_id, account_id, kind, int(version))
            try:
                data_key = self._keyring.unwrap(kek_id, wrapped, aad)
                plain = AESGCM(data_key).decrypt(ciphertext[:NONCE], ciphertext[NONCE:], aad)
            except (SecurityError, InvalidTag) as exc:
                self._log(ref, grant.service, "OPEN", "UNSEAL_FAILED")
                raise SecurityError("SECRET_UNSEAL", "secret does not decrypt") from exc
            self._log(ref, grant.service, "OPEN", "OK")
        return SecretValue(plain.decode())

    def destroy(self, ref: str, *, service: str) -> bool:
        """Crypto-shred: the ciphertext and its wrapped key are deleted, nothing can reopen it."""
        with self._lock:
            n = self._conn.execute("DELETE FROM secrets WHERE ref = ?", (ref,)).rowcount
            self._log(ref, service, "DESTROY", "OK" if n else "MISSING")
        return bool(n)

    def rewrap(self, *, service: str) -> int:
        """Re-seal every data key under the keyring's current KEK (after ``rotate``)."""
        current = self._keyring.current_key_id()
        done = 0
        with self._lock:
            rows = self._conn.execute(
                "SELECT ref, tenant_id, account_id, kind, version, kek_id, wrapped_key FROM secrets"
                " WHERE kek_id != ?",
                (current,),
            ).fetchall()
            for ref, tenant_id, account_id, kind, version, kek_id, wrapped in rows:
                aad = self._aad(ref, tenant_id, account_id, kind, int(version))
                data_key = self._keyring.unwrap(kek_id, wrapped, aad)
                self._conn.execute(
                    "UPDATE secrets SET kek_id = ?, wrapped_key = ? WHERE ref = ?",
                    (current, self._keyring.wrap(current, data_key, aad), ref),
                )
                self._log(ref, service, "REWRAP", "OK")
                done += 1
        return done

    def kek_ids_in_use(self) -> set[str]:
        with self._lock:
            return {r[0] for r in self._conn.execute("SELECT DISTINCT kek_id FROM secrets")}

    def backup(self, dest: Path) -> None:
        """Consistent copy of the vault file (ciphertext only; restoring also needs the keyring)."""
        dest.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            target = sqlite3.connect(str(dest))
            try:
                self._conn.backup(target)
            finally:
                target.close()
        os.chmod(dest, 0o600)

    @staticmethod
    def verify_restore(backup: Path, keyring: Keyring, workdir: Path) -> int:
        """Restore ``backup`` into ``workdir`` and unseal every secret; returns how many opened."""
        copy = workdir / "vault-restore-check.db"
        shutil.copyfile(backup, copy)
        conn = sqlite3.connect(str(copy))
        try:
            rows = conn.execute(
                "SELECT ref, tenant_id, account_id, kind, version, kek_id, wrapped_key, ciphertext FROM"
                " secrets"
            ).fetchall()
        finally:
            conn.close()
            copy.unlink()
        for ref, tenant_id, account_id, kind, version, kek_id, wrapped, ciphertext in rows:
            aad = SecretVault._aad(ref, tenant_id, account_id, kind, int(version))
            try:
                data_key = keyring.unwrap(kek_id, wrapped, aad)
                AESGCM(data_key).decrypt(ciphertext[:NONCE], ciphertext[NONCE:], aad)
            except (SecurityError, InvalidTag) as exc:
                raise StorageError("VAULT_RESTORE", f"secret {ref} does not open from the backup") from exc
        return len(rows)

    def access_log(self, ref: str) -> list[tuple[str, str, str]]:
        with self._lock:
            return [
                (str(s), str(a), str(o))
                for s, a, o in self._conn.execute(
                    "SELECT service, action, outcome FROM access_log WHERE ref = ? ORDER BY id", (ref,)
                )
            ]
