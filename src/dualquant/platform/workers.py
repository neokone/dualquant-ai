"""Background account checks: validate new keys, re-check connected ones, refresh verified equity.

Without this worker a connection stays ``PENDING_VALIDATION`` and its equity goes stale, which blocks
LIVE (spec §17.3: equity older than the policy limit). Each pass handles a bounded batch, goes through
a per-venue circuit breaker and a global pace, so a venue outage or a burst of new subscribers never
turns into a flood of requests (venue limits come first, spec §17.8). One failing account never
stops the others; its error code is stored on the connection.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from dualquant.common.errors import DualQuantError
from dualquant.platform.connections import ConnectionService, ConnStatus, Probe
from dualquant.platform.db import PlatformDB
from dualquant.platform.resilience import CircuitBreaker, RateLimiter, breaker_probe

RECHECKED = (
    ConnStatus.CONNECTED_TRADING,
    ConnStatus.CONNECTED_READ_ONLY,
    ConnStatus.DEGRADED,
    ConnStatus.ERROR,
)


@dataclass
class PassReport:
    checked: int = 0
    by_status: dict[str, int] = field(default_factory=dict)
    skipped_paced: int = 0


class AccountChecker:
    def __init__(
        self,
        db: PlatformDB,
        connections: ConnectionService,
        probe: Probe,
        *,
        breaker: CircuitBreaker | None = None,
        pace: RateLimiter | None = None,
        recheck_ns: int = 6 * 3600 * 10**9,
        batch: int = 200,
        clock_ns: Callable[[], int] = time.time_ns,
    ) -> None:
        self.db, self.connections = db, connections
        self.breaker = breaker or CircuitBreaker()
        self.probe = breaker_probe(probe, self.breaker)
        self.pace = pace or RateLimiter(10, 1.0)  # venue calls per second for the whole platform
        self.recheck_ns, self.batch, self._clock_ns = recheck_ns, batch, clock_ns
        self.last_report = PassReport()

    def due(self) -> list[tuple[str, str]]:
        """New keys first, then the connections whose last check is the oldest."""
        now = self._clock_ns()
        marks = ",".join("?" for _ in RECHECKED)
        sql = (
            "SELECT tenant_id, account_id FROM connections WHERE status = ?"  # noqa: S608 (placeholders only)
            f" OR (status IN ({marks})"
            " AND COALESCE(last_check_ns, 0) <= ?) ORDER BY status != ?, COALESCE(last_check_ns, 0) LIMIT ?"
        )
        rows = self.db.query(
            sql,
            (
                ConnStatus.PENDING_VALIDATION,
                *RECHECKED,
                now - self.recheck_ns,
                ConnStatus.PENDING_VALIDATION,
                self.batch,
            ),
        )
        return [(str(r["tenant_id"]), str(r["account_id"])) for r in rows]

    def run_once(self) -> PassReport:
        report = PassReport()
        for tenant_id, account_id in self.due():
            if not self.pace.allow("venue"):
                report.skipped_paced += 1
                continue
            try:
                status = self.connections.validate(tenant_id, account_id, self.probe)
            except DualQuantError as exc:  # revoked between the query and the check
                status_name = exc.code
            except Exception as exc:  # one account must not stop the pass; counted in the report
                status_name = f"INTERNAL:{type(exc).__name__}"
            else:
                status_name = status.value
            report.checked += 1
            report.by_status[status_name] = report.by_status.get(status_name, 0) + 1
        self.last_report = report
        return report

    def run_forever(self, stop: threading.Event, interval_s: float = 5.0) -> None:
        while not stop.is_set():
            self.run_once()
            stop.wait(interval_s)
