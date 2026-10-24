"""Per-account performance for the dashboard (spec §17.7, deliverables 30 and 25).

Workers record cumulative snapshots in time order (realized PnL, unrealized PnL, fees, funding,
equity, exposure, counts). The summary never turns the last tick into a "profit per second": each
rate is the change in net PnL over an exact calendar window (1 min, 15 min, 1 h, 24 h, all), with
its start, end, method and nature (observed on a venue, or simulated). A window without enough
history says so. The USD/s targets are shown as not demonstrated unless a window of at least 24 h
reached them.

A dashboard read costs the same after a day or after a year: running statistics (first snapshot,
equity peak, maximum drawdown) are kept per stream when a snapshot is recorded, and only the
snapshots at the window starts are read back (one indexed lookup each).
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from dualquant.live.modes import SIMULATION_MODES, ExecutionMode
from dualquant.platform.db import PlatformDB

WINDOWS_S = (60, 900, 3600, 86_400)
TARGETS_USD_S = (Decimal("0.20"), Decimal("0.50"), Decimal("1"), Decimal("5"), Decimal("10"))
METHOD = "Δ(PnL réalisé + latent - frais + funding) / durée calendaire de la fenêtre"


@dataclass(frozen=True, slots=True)
class History:
    first: Snapshot
    peak_equity_usd: Decimal
    max_drawdown_usd: Decimal


@dataclass(frozen=True, slots=True)
class Snapshot:
    tenant_id: str
    account_id: str
    engine: str
    mode: ExecutionMode
    at_ns: int
    realized_usd: Decimal
    unrealized_usd: Decimal
    fees_usd: Decimal  # cumulative costs paid, >= 0
    funding_usd: Decimal  # cumulative funding, signed (+ received)
    equity_usd: Decimal
    exposure_usd: Decimal
    margin_used_usd: Decimal
    orders: int
    fills: int
    rejects: int

    @property
    def net_usd(self) -> Decimal:
        return self.realized_usd + self.unrealized_usd - self.fees_usd + self.funding_usd


def _snap(r: Any) -> Snapshot:
    d = Decimal
    return Snapshot(
        r["tenant_id"],
        r["account_id"],
        r["engine"],
        ExecutionMode(r["mode"]),
        int(r["at_ns"]),
        d(r["realized_usd"]),
        d(r["unrealized_usd"]),
        d(r["fees_usd"]),
        d(r["funding_usd"]),
        d(r["equity_usd"]),
        d(r["exposure_usd"]),
        d(r["margin_used_usd"]),
        int(r["orders"]),
        int(r["fills"]),
        int(r["rejects"]),
    )


class PerformanceStore:
    def __init__(self, db: PlatformDB) -> None:
        self.db = db

    def record(self, s: Snapshot) -> None:
        self.record_many([s])

    def record_many(self, snaps: list[Snapshot]) -> None:
        """Record snapshots (one per stream per worker tick, for instance) in one transaction."""
        if any(s.fees_usd < 0 for s in snaps):
            raise ValueError("fees are cumulative costs and cannot be negative")
        with self.db.tx() as c:
            for s in snaps:
                self._record(c, s)

    @staticmethod
    def _record(c: sqlite3.Connection, s: Snapshot) -> None:
        key = (s.tenant_id, s.account_id, s.engine, s.mode)
        st = c.execute(
            "SELECT * FROM performance_stats WHERE tenant_id = ? AND account_id = ? AND engine = ?"
            " AND mode = ?",
            key,
        ).fetchone()
        if st is not None and s.at_ns <= int(st["last_at_ns"]):
            raise ValueError("snapshots of a stream must be recorded in time order")
        c.execute(
            "INSERT INTO performance VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                *key,
                s.at_ns,
                str(s.realized_usd),
                str(s.unrealized_usd),
                str(s.fees_usd),
                str(s.funding_usd),
                str(s.equity_usd),
                str(s.exposure_usd),
                str(s.margin_used_usd),
                s.orders,
                s.fills,
                s.rejects,
            ),
        )
        if st is None:
            c.execute(
                "INSERT INTO performance_stats VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (*key, s.at_ns, s.at_ns, str(s.equity_usd), "0"),
            )
            return
        peak = max(Decimal(st["peak_equity_usd"]), s.equity_usd)
        dd = max(Decimal(st["max_drawdown_usd"]), peak - s.equity_usd)
        c.execute(
            "UPDATE performance_stats SET last_at_ns = ?, peak_equity_usd = ?, max_drawdown_usd = ?"
            " WHERE tenant_id = ? AND account_id = ? AND engine = ? AND mode = ?",
            (s.at_ns, str(peak), str(dd), *key),
        )

    def history(self, tenant_id: str, account_id: str, engine: str, mode: ExecutionMode) -> History | None:
        key = (tenant_id, account_id, engine, mode)
        st = self.db.one(
            "SELECT * FROM performance_stats WHERE tenant_id = ? AND account_id = ? AND engine = ?"
            " AND mode = ?",
            key,
        )
        if st is None:
            return None
        first = self.db.one(
            "SELECT * FROM performance WHERE tenant_id = ? AND account_id = ? AND engine = ? AND mode = ?"
            " AND at_ns = ?",
            (*key, st["first_at_ns"]),
        )
        if first is None:
            raise ValueError("performance_stats points at a missing first snapshot")
        return History(_snap(first), Decimal(st["peak_equity_usd"]), Decimal(st["max_drawdown_usd"]))

    def points(
        self, tenant_id: str, account_id: str, engine: str, mode: ExecutionMode, now_ns: int
    ) -> list[Snapshot]:
        """The few snapshots :func:`summary` needs: the latest at or before each window start, and the
        latest of all. Each is one indexed lookup, so the cost does not grow with the history."""
        key = (tenant_id, account_id, engine, mode)
        sql = (
            "SELECT * FROM performance WHERE tenant_id = ? AND account_id = ? AND engine = ? AND mode = ?"
            " AND at_ns <= ? ORDER BY at_ns DESC LIMIT 1"
        )
        found: dict[int, Snapshot] = {}
        for bound in (now_ns, *(now_ns - w * 10**9 for w in WINDOWS_S)):
            row = self.db.one(sql, (*key, bound))
            if row is not None:
                found[int(row["at_ns"])] = _snap(row)
        if not found:  # every snapshot is after ``now`` (clock skew): show the latest one
            row = self.db.one(sql, (*key, 2**62))
            if row is not None:
                found[int(row["at_ns"])] = _snap(row)
        return [found[k] for k in sorted(found)]

    def streams(self, tenant_id: str) -> list[tuple[str, str, ExecutionMode]]:
        rows = self.db.query(
            "SELECT account_id, engine, mode FROM performance_stats WHERE tenant_id = ? ORDER BY 1, 2, 3",
            (tenant_id,),
        )
        return [(str(r["account_id"]), str(r["engine"]), ExecutionMode(r["mode"])) for r in rows]


def summary(
    series: list[Snapshot], allocated_usd: Decimal | None, now_ns: int, history: History | None = None
) -> dict[str, Any]:
    """Dashboard block for one (account, engine, mode) stream.

    ``series`` is the whole stream, or only the snapshots at the window starts when ``history``
    carries the running statistics (as :meth:`PerformanceStore.points` and ``history`` return).
    """
    if not series:
        return {"status": "no data"}
    last = series[-1]
    nature = "SIMULATED" if last.mode in SIMULATION_MODES else "OBSERVED"
    if history is None:
        first = series[0]
        peak, max_dd = series[0].equity_usd, Decimal(0)
        for s in series:
            peak = max(peak, s.equity_usd)
            max_dd = max(max_dd, peak - s.equity_usd)
    else:
        first, max_dd = history.first, history.max_drawdown_usd
    windows: list[dict[str, Any]] = []
    for w in (*WINDOWS_S, None):
        start_ns = first.at_ns if w is None else now_ns - w * 10**9
        base = None
        for s in series:
            if s.at_ns <= start_ns:
                base = s
            else:
                break
        if w is None:
            base = first
        label = "all" if w is None else f"{w}s"
        # a window is reported only if a snapshot sits at its start (within 10 %), never stretched
        gap_ok = w is None or (base is not None and start_ns - base.at_ns <= w * 10**8)
        if base is None or last.at_ns <= base.at_ns or not gap_ok:
            windows.append({"window": label, "status": "not enough history"})
            continue
        seconds = Decimal(last.at_ns - base.at_ns) / Decimal(10**9)
        delta = last.net_usd - base.net_usd
        windows.append(
            {
                "window": label,
                "start_ns": base.at_ns,
                "end_ns": last.at_ns,
                "seconds": str(seconds),
                "net_pnl_usd": str(delta),
                "realized_flow_usd": str(last.realized_usd - base.realized_usd),
                "unrealized_change_usd": str(last.unrealized_usd - base.unrealized_usd),
                "net_usd_per_second": str((delta / seconds).quantize(Decimal("0.000001"))),
            }
        )
    long_rates = [
        (Decimal(w["net_usd_per_second"]), w["window"])
        for w in windows
        if "seconds" in w and Decimal(w["seconds"]) >= 86_400
    ]
    targets = []
    for t in TARGETS_USD_S:
        hit = [label for rate, label in long_rates if rate >= t]
        status = f"{nature} over {hit[0]}" if hit else "NOT DEMONSTRATED"
        targets.append({"usd_per_second": str(t), "status": status})
    ret = None
    if allocated_usd is not None and allocated_usd > 0:
        ret = str((last.net_usd / allocated_usd).quantize(Decimal("0.0001")))
    fill_rate = None if last.orders == 0 else f"{last.fills / last.orders:.3f}"
    return {
        "mode": last.mode,
        "nature": nature,
        "as_of_ns": last.at_ns,
        "pnl": {
            "realized_usd": str(last.realized_usd),
            "unrealized_usd": str(last.unrealized_usd),
            "gross_usd": str(last.realized_usd + last.unrealized_usd),
            "fees_usd": str(last.fees_usd),
            "funding_usd": str(last.funding_usd),
            "net_usd": str(last.net_usd),
        },
        "equity_usd": str(last.equity_usd),
        "exposure_usd": str(last.exposure_usd),
        "margin_used_usd": str(last.margin_used_usd),
        "max_drawdown_usd": str(max_dd),
        "return_on_allocated": ret,
        "orders": last.orders,
        "fills": last.fills,
        "rejects": last.rejects,
        "fill_rate": fill_rate,
        "method": METHOD,
        "currency": "USD",
        "windows": windows,
        "targets": targets,
        "note": "Le PnL de marché fluctue et peut être négatif ; une fenêtre n'est pas une projection.",
    }
