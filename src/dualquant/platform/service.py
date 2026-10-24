"""Wiring of the platform services around one data directory."""

from __future__ import annotations

import ctypes
import ctypes.util
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from dualquant.platform.access import LiveAccess
from dualquant.platform.alerts import AlertService
from dualquant.platform.billing import BillingService
from dualquant.platform.connections import ConnectionService
from dualquant.platform.db import PlatformDB
from dualquant.platform.identity import IdentityService
from dualquant.platform.performance import PerformanceStore
from dualquant.platform.plans import BillingPolicy, Catalog, CatalogStore, load_catalog, load_policy
from dualquant.platform.vault import Keyring, LocalKeyring, SecretVault

M_MMAP_THRESHOLD = -3  # glibc mallopt parameter


def tune_allocator(threshold: int = 1 << 20) -> bool:
    """Pin glibc's mmap threshold so large temporary buffers go back to the system when freed.

    Each password check allocates 16 MiB for scrypt. With glibc's default, the threshold rises after
    the first such free and later buffers stay in per-thread arenas: a login burst measured 1 GB of
    resident memory (docs/research/CAPACITY.md), 84 MB with the threshold pinned. Returns False where
    the C library is not glibc (nothing changed).
    """
    if not sys.platform.startswith("linux"):
        return False
    name = ctypes.util.find_library("c")
    if name is None:
        return False
    libc = ctypes.CDLL(name)
    if not hasattr(libc, "mallopt"):
        return False
    return bool(libc.mallopt(M_MMAP_THRESHOLD, threshold))


@dataclass
class Platform:
    db: PlatformDB
    vault: SecretVault
    identity: IdentityService
    catalogs: CatalogStore
    policy: BillingPolicy
    billing: BillingService
    connections: ConnectionService
    access: LiveAccess
    alerts: AlertService
    performance: PerformanceStore
    clock_ns: Callable[[], int] = time.time_ns

    @classmethod
    def open(
        cls,
        data_dir: Path,
        *,
        keyring: Keyring | None = None,
        catalog: Catalog | None = None,
        policy: BillingPolicy | None = None,
        clock_ns: Callable[[], int] = time.time_ns,
    ) -> Platform:
        """``data_dir/platform.db`` and ``data_dir/vault/vault.db``; the keyring lives elsewhere in"
        " production."""
        db = PlatformDB(data_dir / "platform.db")
        kr = keyring or LocalKeyring(data_dir / "keys" / "keyring.json")
        vault = SecretVault(data_dir / "vault" / "vault.db", kr, clock_ns=clock_ns)
        identity = IdentityService(db, vault, clock_ns=clock_ns)
        catalogs = CatalogStore(db)
        catalogs.publish(catalog or load_catalog(), actor="system", at_ns=clock_ns())
        pol = policy or load_policy()
        billing = BillingService(db, catalogs, pol, identity, clock_ns=clock_ns)
        connections = ConnectionService(db, vault, identity, billing, catalogs, clock_ns=clock_ns)
        access = LiveAccess(db, identity, billing, catalogs, pol, clock_ns=clock_ns)
        connections.on_equity(access.record_verified_equity)
        return cls(
            db,
            vault,
            identity,
            catalogs,
            pol,
            billing,
            connections,
            access,
            AlertService(db, clock_ns=clock_ns),
            PerformanceStore(db),
            clock_ns,
        )

    def close(self) -> None:
        self.vault.close()
        self.db.close()
