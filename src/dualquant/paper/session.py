"""Paper / shadow trading session on live public data (spec §14, §16, §23 Phase 8).

The session drives the *same* ``EngineSession`` as the backtest: same instrument, cost
scenario, strategy, independent risk engine, margin gate and simulated execution. Only the
delivery of bars differs, and every difference is journaled:

- bars are fed one closed bar at a time, as soon as the source publishes them;
- a bar processed later than the protected staleness limit cannot open a position
  (``BLOCKED:LATE_DATA``); after a gap in the bar sequence new entries stay blocked for a
  cooldown (``BLOCKED:DATA_GAP``); exits, flattening and protective stops always run;
- funding is the observed settlement: bars reaching a settlement whose rate is not published
  yet are held back (``FUNDING_WAIT``) instead of guessing a rate;
- a revised bar (the source changed a bar already fed) is journaled, never re-fed;
- connection losses are journaled and retried on the next cycle.

Restart: the journal is the source of truth. A new process replays the journaled bars with
the journaled blocking decisions into a fresh engine and checks every journaled state digest;
any divergence fails closed (``PAPER_REPLAY_MISMATCH``).

No order can reach a venue: the only external calls are the source's public reads. Nothing
here is an executed order; alerts say "intention simulée" (spec §16).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import asdict, dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

import pandas as pd

import dualquant
from dualquant.common.errors import ConfigurationError, DataError, SystemFailure
from dualquant.common.events import EngineId
from dualquant.config.models import ExecutionMode, RiskLimits
from dualquant.data.quality import Severity, check_bars
from dualquant.engines.runner import EngineRunReport, EngineRunSpec, EngineSession
from dualquant.instruments.specs import InstrumentSpec
from dualquant.paper.feed import BAR_COLUMNS, MarketSource
from dualquant.paper.journal import Journal
from dualquant.simulation.costs import CostScenario
from dualquant.strategies.catalog import CATALOG, signal_strategy_factory

SIMULATED_MODES = frozenset({ExecutionMode.PAPER, ExecutionMode.SHADOW})
ALERT_DECISIONS = ("ENTRY", "EXIT", "FLATTEN", "REFUSED", "BLOCKED")
# local clock minus the venue book timestamp; includes network delay, so it is an upper bound
MAX_CLOCK_SKEW_MS = 2_000


@dataclass(frozen=True, slots=True)
class PaperConfig:
    mode: ExecutionMode
    engine_id: EngineId
    strategy: str
    scenario: CostScenario = CostScenario.DEGRADED
    capital: str = "20"
    seed: int = 20261016
    base_latency_ns: int = 100_000_000
    warmup_bars: int = 600
    settle_grace_s: float = 5.0  # wait after a bar closes before asking for it
    gap_cooldown_bars: int = 30  # entries blocked for this many bars after a sequence gap

    def check(self) -> None:
        if self.mode not in SIMULATED_MODES:
            raise ConfigurationError(
                "MODE_NOT_SIMULATED", f"paper sessions run only in {sorted(SIMULATED_MODES)}, not {self.mode}"
            )
        if self.strategy not in CATALOG:
            raise ConfigurationError("UNKNOWN_STRATEGY", f"{self.strategy} is not in the catalogue")
        if self.warmup_bars < 50 or self.gap_cooldown_bars < 0 or self.settle_grace_s < 0:
            raise ConfigurationError("PAPER_CONFIG", "warmup >= 50 bars, cooldown >= 0, grace >= 0")
        if Decimal(self.capital) <= 0:
            raise ConfigurationError("PAPER_CONFIG", "capital must be positive")


def _digest(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _rows(frame: pd.DataFrame) -> list[list[float | int]]:
    stamps = pd.DatetimeIndex(frame.index).as_unit("ns").asi8  # type: ignore[attr-defined]
    values = frame[list(BAR_COLUMNS)].to_numpy(dtype=float)
    return [[int(t), *map(float, v)] for t, v in zip(stamps, values, strict=True)]


def _frame(rows: list[list[float | int]], attrs: dict[str, Any]) -> pd.DataFrame:
    index = pd.to_datetime([int(r[0]) for r in rows], unit="ns", utc=True).rename("bar_open_time")
    frame = pd.DataFrame([r[1:] for r in rows], columns=list(BAR_COLUMNS), index=index, dtype=float)
    frame.attrs.update(attrs)
    return frame


class PaperSession:
    """One paper/shadow session bound to one journal file (single writer)."""

    def __init__(
        self,
        config: PaperConfig,
        source: MarketSource,
        spec: InstrumentSpec,
        limits: RiskLimits,
        journal_path: Path,
        *,
        clock: Callable[[], pd.Timestamp],
        on_alert: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        config.check()
        if spec.engine_id is not config.engine_id:
            raise ConfigurationError(
                "ENGINE_SPEC_MISMATCH", f"{spec.instrument_id} is not {config.engine_id}"
            )
        self.config, self.source, self.spec, self.limits = config, source, spec, limits
        self.clock, self.on_alert = clock, on_alert
        self.step = source.freq
        self.max_lag = pd.Timedelta(limits.max_data_staleness_ns, unit="ns")
        self.identity = {
            "config": {k: str(v) for k, v in asdict(config).items()},
            "source": source.name,
            "spec": _digest(spec.model_dump(mode="json")),
            "limits": limits.fingerprint(),
            "dualquant": dualquant.__version__,
        }
        self.journal = Journal(journal_path)
        self._cooldown = 0
        self._consecutive_errors = 0
        self._stale_alerted = False
        self._funding_wait_alerted: int | None = None
        self._last_row: list[float | int] = []
        try:
            if len(self.journal):
                self._resume()
            else:
                self._start()
        except BaseException:
            self.journal.close()
            raise

    # -- construction ----------------------------------------------------------------------------
    def _engine(self, warmup: pd.DataFrame, funding: tuple[tuple[int, Decimal], ...]) -> EngineSession:
        cfg = self.config
        if not funding:
            raise DataError("FUNDING_UNAVAILABLE", "no observed funding settlement from the source")
        # bar events carry their close time: the first tradable bar is the first live bar
        trade_start = int(warmup.index[-1].value) + 2 * int(self.step.value)
        factory = signal_strategy_factory(
            CATALOG[cfg.strategy].make_signal, cfg.engine_id, self.limits, trade_start_ns=trade_start
        )
        run = EngineRunSpec(
            cfg.engine_id,
            self.spec,
            warmup,
            self.step,
            Decimal(cfg.capital),
            cfg.scenario,
            cfg.seed,
            cfg.base_latency_ns,
            factory,
            f"{cfg.mode}:{cfg.strategy}",
            funding=funding,
        )
        session = EngineSession(run)
        if not hasattr(session.strategy, "entries_blocked"):
            session.dispose()
            raise ConfigurationError("STRATEGY_UNBLOCKABLE", "paper strategies must support entry blocking")
        return session

    def _last_closed_open(self, now: pd.Timestamp) -> pd.Timestamp:
        visible = now - pd.Timedelta(seconds=self.config.settle_grace_s)
        step = int(self.step.value)
        return pd.Timestamp(int(visible.value) // step * step - step, tz="UTC")

    def _start(self) -> None:
        now = self.clock()
        last = self._last_closed_open(now)
        first = last - self.step * (self.config.warmup_bars - 1)
        warmup = self.source.bars(first, last + self.step)
        self._require_quality(warmup)
        if len(warmup) != self.config.warmup_bars:
            raise DataError(
                "WARMUP_INCOMPLETE", f"{len(warmup)} of {self.config.warmup_bars} warm-up bars available"
            )
        funding = self.source.funding(now)
        self.journal.append(
            "SESSION_START",
            {
                **self.identity,
                "started_at": str(now),
                "funding": [[t, str(r)] for t, r in funding],
                "warmup": _rows(warmup),
                "simulated": True,
            },
        )
        self.engine = self._engine(warmup, funding)
        self.engine.strategy.entries_blocked = "WARMUP"
        self.engine.feed(warmup)
        self._last_row = _rows(warmup)[-1]
        self.journal.append("STATE", self._state())

    def _resume(self) -> None:
        records = list(self.journal.records())
        head = records[0]
        if head["kind"] != "SESSION_START":
            raise SystemFailure("JOURNAL_LAYOUT", "journal does not begin with SESSION_START")
        start = head["body"]
        mismatch = {k: (start.get(k), v) for k, v in self.identity.items() if start.get(k) != v}
        if mismatch:
            raise ConfigurationError(
                "JOURNAL_CONFIG_MISMATCH", f"journal was written by another setup: {mismatch}"
            )
        funding = tuple((int(t), Decimal(r)) for t, r in start["funding"])
        warmup = _frame(start["warmup"], {"synthetic": False, "source": self.source.name})
        self.engine = self._engine(warmup, funding)
        self.engine.strategy.entries_blocked = "WARMUP"
        self.engine.feed(warmup)
        self._last_row = start["warmup"][-1]
        checked = 0
        for rec in records[1:]:
            kind, body = rec["kind"], rec["body"]
            if kind == "FUNDING":
                self.engine.carry.extend_rates(
                    str(self.engine.instrument.id),
                    tuple((int(t), Decimal(r)) for t, r in body["settlements"]),
                )
            elif kind == "BARS":
                self.engine.strategy.entries_blocked = body["blocked"]
                self.engine.feed(_frame(body["rows"], {"synthetic": False, "source": self.source.name}))
                self._cooldown = body["cooldown_after"]
                self._last_row = body["rows"][-1]
            elif kind == "STATE":
                state = self._state()
                if state["digest"] != body["digest"]:
                    raise SystemFailure(
                        "PAPER_REPLAY_MISMATCH", f"replayed state differs at journal line {rec['seq']}"
                    )
                checked += 1
            elif kind == "SESSION_END":
                raise SystemFailure("SESSION_ENDED", "this journal belongs to a finished session")
        self.journal.append(
            "SESSION_RESUMED",
            {"at": str(self.clock()), "states_verified": checked, "bars_fed": self.engine.bars_fed},
        )

    # -- helpers ---------------------------------------------------------------------------------
    def _state(self) -> dict[str, Any]:
        state = self.engine.state()
        return {"digest": _digest(state), **state}

    def _require_quality(self, frame: pd.DataFrame) -> None:
        if not len(frame):
            return
        report = check_bars(frame, self.step, max_gap_factor=100_000)  # gaps are handled separately
        critical = [f.check for f in report.findings if f.severity is Severity.CRITICAL]
        if critical:
            raise DataError("QUALITY_REJECT", f"critical data findings: {critical}")

    def _alert(self, kind: str, now: pd.Timestamp, **details: Any) -> None:
        last = self.engine.last_bar_open_ns
        freshness = None if last is None else (now - pd.Timestamp(last + int(self.step.value), tz="UTC"))
        alert = {
            "mode": str(self.config.mode),
            "engine": str(self.config.engine_id),
            "instrument": self.spec.instrument_id,
            "source": self.source.name,
            "at": str(now),
            "data_age_s": None if freshness is None else round(freshness.total_seconds(), 3),
            "status": "SIMULÉ : intention simulée, aucun ordre réel",
            "kind": kind,
            "strategy": self.config.strategy,
            "version": dualquant.__version__,
            **details,
        }
        self.journal.append("ALERT", alert)
        if self.on_alert is not None:
            self.on_alert(alert)

    def _sync_funding(self, now: pd.Timestamp) -> None:
        settlements = self.source.funding(now)
        iid = str(self.engine.instrument.id)
        known = self.engine.carry.known_until(iid) or 0
        fresh = tuple((t, r) for t, r in settlements if t > known)
        if fresh:
            self.journal.append("FUNDING", {"settlements": [[t, str(r)] for t, r in fresh]})
            self.engine.carry.extend_rates(iid, fresh)

    def _feedable(self, bars: pd.DataFrame) -> pd.DataFrame:
        """Bars whose settlements are all published; later bars wait for the next cycle."""
        iid = str(self.engine.instrument.id)
        known = self.engine.carry.known_until(iid) or 0
        closes = pd.DatetimeIndex(bars.index).as_unit("ns").asi8 + int(self.step.value)  # type: ignore[attr-defined]
        ok = [self.engine.carry.boundary_at_or_before(iid, int(c)) <= known for c in closes]
        n = ok.index(False) if False in ok else len(ok)
        return bars.iloc[:n]

    # -- one polling step --------------------------------------------------------------------------
    def cycle(self) -> int:
        """Fetch and process newly closed bars; returns how many bars were fed (never raises
        on a data or connection problem: it is journaled and retried on the next cycle)."""
        now = self.clock()
        last_fed = self.engine.last_bar_open_ns
        assert last_fed is not None
        last_fed_ts = pd.Timestamp(last_fed, tz="UTC")
        target = self._last_closed_open(now)
        lag = now - (last_fed_ts + self.step)
        if lag > self.max_lag + self.step and not self._stale_alerted:
            self._stale_alerted = True
            self._alert("DATA_STALE", now, detail=f"no new closed bar for {lag}")
        if target <= last_fed_ts:
            return 0
        try:
            fetched = self.source.bars(last_fed_ts, target + self.step)
            self._require_quality(fetched)
            self._sync_funding(now)
        except DataError as exc:
            self._consecutive_errors += 1
            self.journal.append(
                "SOURCE_ERROR",
                {"at": str(now), "code": exc.code, "message": str(exc), "n": self._consecutive_errors},
            )
            if self._consecutive_errors in {1, 5, 20} or self._consecutive_errors % 100 == 0:
                self._alert("SOURCE_ERROR", now, code=exc.code, consecutive=self._consecutive_errors)
            return 0
        if self._consecutive_errors:
            self.journal.append(
                "SOURCE_RECOVERED", {"at": str(now), "after_errors": self._consecutive_errors}
            )
            self._consecutive_errors = 0
        self._check_revision(fetched, last_fed_ts, now)
        new = fetched[fetched.index > last_fed_ts]
        if not len(new):
            return 0
        expected = pd.date_range(last_fed_ts + self.step, new.index[-1], freq=self.step, tz="UTC")
        missing = expected.difference(pd.DatetimeIndex(new.index))
        if len(missing):
            self.journal.append(
                "DATA_GAP", {"at": str(now), "missing": len(missing), "first": str(missing[0])}
            )
            self._alert("DATA_GAP", now, missing=len(missing), first=str(missing[0]))
        feedable = self._feedable(new)
        if len(feedable) < len(new):
            waiting = int(new.index[len(feedable)].value)
            if self._funding_wait_alerted != waiting:
                self._funding_wait_alerted = waiting
                self.journal.append("FUNDING_WAIT", {"at": str(now), "held_bars": len(new) - len(feedable)})
        fed = 0
        prev = last_fed_ts
        for ts in feedable.index:
            if ts - prev > self.step:
                self._cooldown = self.config.gap_cooldown_bars
            fed += self._feed_one(feedable.loc[[ts]], now)
            prev = ts
        if fed:
            self._stale_alerted = False
        return fed

    def _check_revision(self, fetched: pd.DataFrame, last_fed_ts: pd.Timestamp, now: pd.Timestamp) -> None:
        if last_fed_ts not in fetched.index:
            return
        current = _rows(fetched.loc[[last_fed_ts]])[0]
        if current != self._last_row:
            self.journal.append("BAR_REVISED", {"at": str(now), "fed": self._last_row, "now": current})
            self._last_row = current  # report each revision once

    def _feed_one(self, bar: pd.DataFrame, now: pd.Timestamp) -> int:
        close = bar.index[0] + self.step
        lag = now - close
        if lag > self.max_lag:
            blocked: str | None = "LATE_DATA"
        elif self._cooldown > 0:
            blocked = "DATA_GAP"
        else:
            blocked = None
        if self._cooldown > 0:
            self._cooldown -= 1
        before = dict(self.engine.state()["decisions"])
        self.journal.append(
            "BARS",
            {
                "rows": _rows(bar),
                "blocked": blocked,
                "lag_s": round(lag.total_seconds(), 3),
                "processed_at": str(now),
                "cooldown_after": self._cooldown,
            },
        )
        self.engine.strategy.entries_blocked = blocked
        self.engine.feed(bar)
        self._last_row = _rows(bar)[0]
        state = self._state()
        self.journal.append("STATE", state)
        changed = {
            k: v - before.get(k, 0)
            for k, v in state["decisions"].items()
            if v != before.get(k, 0) and k.startswith(ALERT_DECISIONS)
        }
        if changed:
            self._alert(
                "DECISION",
                now,
                bar_close=str(close),
                decisions=changed,
                reference_price=float(bar["close"].iloc[0]),
                price_note="prix de référence = clôture de la barre, pas un prix d'exécution",
                equity=state["equity"],
                net_position=state["net_position"],
            )
        if blocked is None:
            self._observe_book(now)
        return 1

    def _observe_book(self, now: pd.Timestamp) -> None:
        """Observed spread versus the modelled one: a measured paper/backtest difference."""
        try:
            bid, ask, venue_ms = self.source.book(now)
        except DataError as exc:
            self.journal.append("BOOK_ERROR", {"at": str(now), "code": exc.code})
            return
        tick = float(self.spec.tick_size or 0)
        modelled = float(self.engine.spread)
        skew_ms = int(now.value // 1_000_000) - venue_ms
        self.journal.append(
            "BOOK",
            {
                "at": str(now),
                "bid": bid,
                "ask": ask,
                "venue_ms": venue_ms,
                "clock_skew_ms": skew_ms,
                "spread": ask - bid,
                "spread_ticks": (ask - bid) / tick if tick else None,
                "modelled_spread": modelled,
            },
        )
        if abs(skew_ms) > MAX_CLOCK_SKEW_MS:
            self._alert("CLOCK_SKEW", now, skew_ms=skew_ms)

    # -- end ---------------------------------------------------------------------------------------
    def close(self) -> None:
        """Stop this process; the session can be resumed from the journal later."""
        self.engine.dispose()
        self.journal.close()

    def finish(self) -> EngineRunReport:
        """End the session for good: final report, ledger reconciliation, SESSION_END record."""
        try:
            report = self.engine.finish()
            self.journal.append(
                "SESSION_END",
                {
                    "at": str(self.clock()),
                    "net_pnl": report.net_pnl,
                    "fills": report.fills,
                    "bars": report.bars,
                    "ledger_gap": report.ledger_gap,
                    "decisions": report.decisions,
                },
            )
            return report
        finally:
            self.journal.close()
