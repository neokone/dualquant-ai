"""Per-account performance for the dashboard (spec §17.7, deliverables 30 and 25).

Workers record cumulative snapshots (realized PnL, unrealized PnL, fees, funding, equity, exposure,
counts). The summary never turns the last tick into a "profit per second": each rate is the change
in net PnL over an exact calendar window (1 min, 15 min, 1 h, 24 h, all), with its start, end,
method and nature (observed on a venue, or simulated). A window without enough history says so.
The USD/s targets are shown as not demonstrated unless a window of at least 24 h reached them.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from dualquant.live.modes import SIMULATION_MODES, ExecutionMode
from dualquant.platform.db import PlatformDB

WINDOWS_S = (60, 900, 3600, 86_400)
TARGETS_USD_S = (Decimal("0.20"), Decimal("0.50"), Decimal("1"), Decimal("5"), Decimal("10"))
METHOD = "Δ(PnL réalisé + latent - frais + funding) / durée calendaire de la fenêtre"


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
        if s.fees_usd < 0:
            raise ValueError("fees are cumulative costs and cannot be negative")
        with self.db.tx() as c:
            c.execute(
                "INSERT INTO performance VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    s.tenant_id,
                    s.account_id,
                    s.engine,
                    s.mode,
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

    def series(self, tenant_id: str, account_id: str, engine: str, mode: ExecutionMode) -> list[Snapshot]:
        rows = self.db.query(
            "SELECT * FROM performance WHERE tenant_id = ? AND account_id = ? AND engine = ? AND mode = ?"
            " ORDER BY at_ns",
            (tenant_id, account_id, engine, mode),
        )
        return [_snap(r) for r in rows]

    def streams(self, tenant_id: str) -> list[tuple[str, str, ExecutionMode]]:
        rows = self.db.query(
            "SELECT DISTINCT account_id, engine, mode FROM performance WHERE tenant_id = ? ORDER BY 1, 2, 3",
            (tenant_id,),
        )
        return [(str(r["account_id"]), str(r["engine"]), ExecutionMode(r["mode"])) for r in rows]


def summary(series: list[Snapshot], allocated_usd: Decimal | None, now_ns: int) -> dict[str, Any]:
    """Dashboard block for one (account, engine, mode) stream."""
    if not series:
        return {"status": "no data"}
    last = series[-1]
    nature = "SIMULATED" if last.mode in SIMULATION_MODES else "OBSERVED"
    peak, max_dd = series[0].equity_usd, Decimal(0)
    for s in series:
        peak = max(peak, s.equity_usd)
        max_dd = max(max_dd, peak - s.equity_usd)
    windows: list[dict[str, Any]] = []
    for w in (*WINDOWS_S, None):
        start_ns = series[0].at_ns if w is None else now_ns - w * 10**9
        base = None
        for s in series:
            if s.at_ns <= start_ns:
                base = s
            else:
                break
        if w is None:
            base = series[0]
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
