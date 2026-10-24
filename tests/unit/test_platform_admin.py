"""Operations commands: backup, restore check, KEK rotation and audit verification."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from dualquant.common.errors import DualQuantError
from dualquant.platform.service import Platform
from dualquant.platform.vault import LocalKeyring, ServiceGrant
from tests.unit.test_platform import Clock, creds, sellable_catalog

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("platform_admin", ROOT / "scripts/platform_admin.py")
assert _spec is not None and _spec.loader is not None
admin = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(admin)


def test_backup_restore_check_and_kek_rotation(tmp_path: Path) -> None:
    data, keyring = tmp_path / "data", tmp_path / "keys" / "keyring.json"
    clock = Clock()
    p = Platform.open(data, keyring=LocalKeyring(keyring), catalog=sellable_catalog(), clock_ns=clock)
    tid, _ = p.identity.create_subscriber("ops@example.org", "correct horse battery", "ops")
    principal = p.identity.principal(p.identity.login("ops@example.org", "correct horse battery"))
    p.billing.start(principal, "PRO")
    ref = p.vault.seal(tid, "acc_ops", "OKX:api", creds()["secret"], service="connection-validator")
    p.close()

    out = admin.backup(data, keyring, tmp_path / "b1")
    assert out["files"] == ["platform.db", "vault.db"]
    assert not (tmp_path / "b1" / "keyring.json").exists()  # the keyring is kept apart
    with pytest.raises(FileExistsError):
        admin.backup(data, keyring, tmp_path / "b1")  # an earlier backup is never overwritten
    checked = admin.verify_backup(keyring, tmp_path / "b1")
    assert checked["secrets_opened"] == 1 and checked["tenants"] >= 1 and checked["audit_rows"] > 0

    rot = admin.rotate_kek(data, keyring, retire_old=True)
    assert rot["rewrapped"] == 1 and rot["retired"] and rot["old"] != rot["new"]
    p = Platform.open(data, keyring=LocalKeyring(keyring), catalog=sellable_catalog(), clock_ns=clock)
    assert p.vault.open(ref, ServiceGrant("connection-validator", tid, "acc_ops")).reveal() == (
        creds()["secret"].reveal()
    )
    p.close()
    with pytest.raises(DualQuantError):  # the old backup needs the retired KEK
        admin.verify_backup(keyring, tmp_path / "b1")
    assert admin.verify_audit(data)["audit_rows"] > 0
