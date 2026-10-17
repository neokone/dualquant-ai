"""Phase 8: paper/shadow sessions on a replayed real feed (no network, no order path)."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pandas as pd
import pytest

from dualquant.common.errors import ConfigurationError, StorageError, SystemFailure
from dualquant.common.events import EngineId
from dualquant.config.models import DualQuantConfig, ExecutionMode
from dualquant.data.mexc import funding_series
from dualquant.data.snapshots import latest_snapshot, read_snapshot
from dualquant.engines.runner import EngineRunSpec, run_engine
from dualquant.instruments.specs import load_spec
from dualquant.paper.feed import ReplaySource
from dualquant.paper.journal import Journal
from dualquant.paper.report import evaluate_protocol, protocol_markdown, summarize, to_markdown
from dualquant.paper.session import PaperConfig, PaperSession
from dualquant.research.datasets import load_real_dataset
from dualquant.simulation.costs import CostScenario
from dualquant.strategies.catalog import CATALOG, signal_strategy_factory
from tests.conftest import ROOT

WARMUP = 120
LIVE = 240
STEP = pd.Timedelta(minutes=5)
SPEC = load_spec(ROOT / "config/instruments/engine_a_mexc_btc_usdt_perp.yaml")
STRATEGY = "mean_reversion_z"  # trades often on 5-minute bars: exercises entries and exits


@pytest.fixture(scope="module")
def market() -> tuple[pd.DataFrame, pd.DataFrame]:
    ds = load_real_dataset("mexc_btc_usdt_min5", ROOT)
    bars = ds.bars.iloc[20_030 : 20_030 + WARMUP + LIVE + 1]  # first settlement ~70 bars in
    funding = read_snapshot(latest_snapshot(ROOT / "data/raw/mexc", "BTC_USDT_funding_"))
    return bars, funding


class Clock:
    def __init__(self, at: pd.Timestamp) -> None:
        self.at = at

    def __call__(self) -> pd.Timestamp:
        return self.at


def _config(**kw: object) -> PaperConfig:
    base = PaperConfig(ExecutionMode.PAPER, EngineId.ENGINE_A_CRYPTO, STRATEGY, warmup_bars=WARMUP)
    return replace(base, **kw)  # type: ignore[arg-type]


def _close(bars: pd.DataFrame, i: int) -> pd.Timestamp:
    return bars.index[i] + STEP


def _open(
    path: Path,
    source: ReplaySource,
    clock: Clock,
    config: DualQuantConfig,
    alerts: list[dict[str, object]] | None = None,
    **kw: object,
) -> PaperSession:
    sink = alerts.append if alerts is not None else None
    return PaperSession(_config(**kw), source, SPEC, config.risk_a, path, clock=clock, on_alert=sink)


def _drive(session: PaperSession, clock: Clock, bars: pd.DataFrame, upto: int, start: int = WARMUP) -> None:
    for i in range(start, upto):
        clock.at = _close(bars, i) + pd.Timedelta(seconds=6)
        session.cycle()


def _bodies(journal: Path, kind: str) -> Iterator[dict[str, object]]:
    with Journal(journal) as j:
        rows = [r["body"] for r in j.records(kind)]
    return iter(rows)


def test_paper_decisions_equal_backtest(
    tmp_path: Path, market: tuple[pd.DataFrame, pd.DataFrame], config: DualQuantConfig
) -> None:
    bars, funding = market
    source = ReplaySource(bars, STEP, funding)
    clock = Clock(_close(bars, WARMUP - 1) + pd.Timedelta(seconds=6))
    session = _open(tmp_path / "j.jsonl", source, clock, config)
    _drive(session, clock, bars, WARMUP + LIVE)
    paper = session.finish()
    # same bars, configuration and seeds through the backtest path
    same = bars.iloc[: WARMUP + LIVE]
    trade_start = int(_close(bars, WARMUP).value)  # first live bar
    factory = signal_strategy_factory(
        CATALOG[STRATEGY].make_signal, EngineId.ENGINE_A_CRYPTO, config.risk_a, trade_start_ns=trade_start
    )
    run = EngineRunSpec(
        EngineId.ENGINE_A_CRYPTO,
        SPEC,
        same,
        STEP,
        Decimal("20"),
        CostScenario.DEGRADED,
        20261016,
        100_000_000,
        factory,
        STRATEGY,
        funding=funding_series(funding, same.index[0], same.index[-1] + STEP),
    )
    backtest = run_engine(run)
    assert paper.bars == backtest.bars == WARMUP + LIVE
    assert paper.decisions == backtest.decisions
    assert (paper.fills_digest, paper.net_pnl, paper.commissions, paper.carry) == (
        backtest.fills_digest,
        backtest.net_pnl,
        backtest.commissions,
        backtest.carry,
    )
    assert paper.equity_curve == backtest.equity_curve
    assert paper.decisions.get("ENTRY", 0) >= 3, paper.decisions  # the comparison is not vacuous
    assert not any(k.startswith("BLOCKED") for k in paper.decisions)
    books = list(_bodies(tmp_path / "j.jsonl", "BOOK"))
    assert len(books) == LIVE and all(b["modelled_spread"] for b in books)


def test_restart_replays_journal_and_continues_identically(
    tmp_path: Path, market: tuple[pd.DataFrame, pd.DataFrame], config: DualQuantConfig
) -> None:
    bars, funding = market
    clock = Clock(_close(bars, WARMUP - 1) + pd.Timedelta(seconds=6))
    straight = _open(tmp_path / "a.jsonl", ReplaySource(bars, STEP, funding), clock, config)
    _drive(straight, clock, bars, WARMUP + LIVE)
    expected = straight.finish()

    clock.at = _close(bars, WARMUP - 1) + pd.Timedelta(seconds=6)
    path = tmp_path / "b.jsonl"
    first = _open(path, ReplaySource(bars, STEP, funding), clock, config)
    _drive(first, clock, bars, WARMUP + 100)
    first.close()  # process stops (crash or deploy): no SESSION_END
    with pytest.raises(StorageError, match="JOURNAL_LOCKED"):
        with Journal(path), Journal(path):
            pass
    second = _open(path, ReplaySource(bars, STEP, funding), clock, config)
    resumed = list(_bodies_open(second, "SESSION_RESUMED"))
    assert resumed and resumed[0]["states_verified"] == 101  # warm-up state + one per bar
    _drive(second, clock, bars, WARMUP + LIVE, start=WARMUP + 100)
    got = second.finish()
    assert (got.fills_digest, got.net_pnl, got.decisions) == (
        expected.fills_digest,
        expected.net_pnl,
        expected.decisions,
    )
    with pytest.raises(SystemFailure, match="SESSION_ENDED"):
        _open(path, ReplaySource(bars, STEP, funding), clock, config)
    summary = summarize(path)
    assert summary.ended and summary.resumes == 1 and summary.states_verified == 101
    assert summary.live_bars == LIVE and summary.decisions == got.decisions
    assert summary.lag_s["max"] == pytest.approx(6.0) and summary.clock_skew_ms["max"] == 0
    assert "aucun ordre réel" in to_markdown(summary)
    protocol = ROOT / "research/protocols/PAPER-V1.yaml"
    verdict, results = evaluate_protocol(summary, protocol)
    assert verdict == "NOT_ELIGIBLE"  # no strategy has passed the research gates
    eligible = tmp_path / "p.yaml"
    eligible.write_text(
        protocol.read_text().replace("eligible_strategies: []", f"eligible_strategies: [{STRATEGY}]")
    )
    verdict, results = evaluate_protocol(summary, eligible)
    failed = {r.name for r in results if not r.ok}
    assert verdict == "FAIL" and "durée (jours)" in failed and "barres live" in failed
    assert "redémarrages vérifiés" not in failed and "session terminée" not in failed
    assert "ÉCHEC" in protocol_markdown("PAPER-V1", verdict, results)


def _bodies_open(session: PaperSession, kind: str) -> Iterator[dict[str, object]]:
    return (r["body"] for r in session.journal.records(kind))


def test_replay_divergence_and_tampering_fail_closed(
    tmp_path: Path, market: tuple[pd.DataFrame, pd.DataFrame], config: DualQuantConfig
) -> None:
    bars, funding = market
    clock = Clock(_close(bars, WARMUP - 1) + pd.Timedelta(seconds=6))
    path = tmp_path / "j.jsonl"
    session = _open(path, ReplaySource(bars, STEP, funding), clock, config)
    _drive(session, clock, bars, WARMUP + 20)
    session.close()
    with pytest.raises(ConfigurationError, match="JOURNAL_CONFIG_MISMATCH"):
        _open(path, ReplaySource(bars, STEP, funding), clock, config, scenario=CostScenario.STRESS)
    lines = path.read_text().splitlines()
    tampered = [re.sub(r'"lag_s":[0-9.]+', '"lag_s":0.0', line, count=1) for line in lines]
    assert tampered != lines
    path.write_text("\n".join(tampered) + "\n")
    with pytest.raises(StorageError, match="JOURNAL_TAMPERED"):
        Journal(path)
    # a torn last line (crash during write) is cut off, kept aside and journaled
    path.write_text("\n".join(lines) + "\n" + lines[-1][:40])
    with Journal(path) as j:
        assert [r["kind"] for r in j.records()][-1] == "JOURNAL_REPAIRED"
    assert list(tmp_path.glob("j.jsonl.torn-*"))


def test_connection_loss_late_data_and_staleness(
    tmp_path: Path, market: tuple[pd.DataFrame, pd.DataFrame], config: DualQuantConfig
) -> None:
    bars, funding = market
    alerts: list[dict[str, object]] = []
    clock = Clock(_close(bars, WARMUP - 1) + pd.Timedelta(seconds=6))
    # calls: 1 warm-up bars, 2 funding at start; then per cycle: bars, funding, book per bar
    source = ReplaySource(bars, STEP, funding, fail=frozenset({3, 5}))
    session = _open(tmp_path / "j.jsonl", source, clock, config, alerts)
    clock.at = _close(bars, WARMUP) + pd.Timedelta(seconds=6)
    assert session.cycle() == 0  # injected loss on the bar fetch
    assert session.cycle() == 0  # injected loss on the funding fetch
    assert session.cycle() == 1  # recovered
    # outage: the feed publishes nothing for 30 bars; staleness is alerted once per episode
    session.source = ReplaySource(bars.iloc[: WARMUP + 1], STEP, funding)
    clock.at = _close(bars, WARMUP + 30) + pd.Timedelta(seconds=6)
    assert session.cycle() == 0 and session.cycle() == 0
    assert sum(a["kind"] == "DATA_STALE" for a in alerts) == 1
    # the backlog arrives: bars older than the staleness limit cannot open positions
    session.source = ReplaySource(bars, STEP, funding)
    assert session.cycle() == 30
    blocked = [b["blocked"] for b in _bodies_open(session, "BARS")]
    assert blocked[-30:] == ["LATE_DATA"] * 29 + [None]
    assert all(str(a["status"]).startswith("SIMULÉ") for a in alerts)
    errors = list(_bodies_open(session, "SOURCE_ERROR"))
    assert [e["n"] for e in errors] == [1, 2] and list(_bodies_open(session, "SOURCE_RECOVERED"))
    session.close()


def test_gap_cooldown_revision_and_funding_wait(
    tmp_path: Path, market: tuple[pd.DataFrame, pd.DataFrame], config: DualQuantConfig
) -> None:
    bars, funding = market
    source = ReplaySource(bars, STEP, funding, funding_delay=pd.Timedelta(minutes=12))
    gap = bars.index[WARMUP + 5 : WARMUP + 7]
    source.drop(pd.DatetimeIndex(gap))
    clock = Clock(_close(bars, WARMUP - 1) + pd.Timedelta(seconds=6))
    path = tmp_path / "j.jsonl"
    session = _open(path, source, clock, config, gap_cooldown_bars=4)
    _drive(session, clock, bars, WARMUP + 3)
    source.revise(bars.index[WARMUP + 2], close=float(bars["close"].iloc[WARMUP + 2]) + 1.0)
    _drive(session, clock, bars, WARMUP + LIVE, start=WARMUP + 3)
    blocked = [b["blocked"] for b in _bodies_open(session, "BARS")]
    assert blocked[5:9] == ["DATA_GAP"] * 4 and blocked[9] is None
    assert list(_bodies_open(session, "DATA_GAP"))
    revised = list(_bodies_open(session, "BAR_REVISED"))
    assert len(revised) == 1
    settlements = [s for s in funding.index if bars.index[WARMUP] < s <= bars.index[WARMUP + LIVE - 1]]
    assert settlements, "test window must cross a funding settlement"
    assert list(_bodies_open(session, "FUNDING_WAIT"))
    assert session.engine.bars_fed == WARMUP + LIVE - 2  # all published bars eventually fed
    session.close()


@pytest.mark.parametrize(
    "mode", [ExecutionMode.LIVE, ExecutionMode.LIVE_CANARY, ExecutionMode.BACKTEST, ExecutionMode.RESEARCH]
)
def test_only_simulated_modes_can_run(mode: ExecutionMode) -> None:
    with pytest.raises(ConfigurationError, match="MODE_NOT_SIMULATED"):
        _config(mode=mode).check()


def test_paper_and_data_code_has_no_order_or_credential_path() -> None:
    forbidden = re.compile(r"api[_-]?key|secret|signature|/order|private|submit_order|place_order", re.I)
    for pkg in ("paper", "data"):
        for file in (ROOT / "src/dualquant" / pkg).glob("*.py"):
            hits = [line for line in file.read_text().splitlines() if forbidden.search(line)]
            assert not hits, f"{file.name}: {hits}"
