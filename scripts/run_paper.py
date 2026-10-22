"""Phase 8: run a PAPER or SHADOW session on the live MEXC public feed (no real order path).

The session journal is the source of truth: stopping the process (Ctrl-C, SIGTERM, crash)
keeps it resumable, and the next start replays and verifies it before continuing.

Usage:
  poetry run python -I scripts/run_paper.py [--mode PAPER|SHADOW] [--strategy trend_ema]
      [--interval Min5] [--journal PATH] [--minutes N | --cycles N] [--finish] [--report OUT.md]
      [--reset-kill-switch SCOPE:KEY --operator NAME --reason TEXT]

A heartbeat watchdog runs on its own thread: if the trading loop or the feed goes silent for
longer than the protected ``heartbeat_timeout_ns``, the kill switch trips and new entries stop.
A trip survives restarts; only ``--reset-kill-switch`` with a named operator and a reason clears it.
"""

from __future__ import annotations

import argparse
import json
import signal
import sys
import time
from pathlib import Path
from types import FrameType

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dualquant.common.events import EngineId  # noqa: E402
from dualquant.config.loader import load_config  # noqa: E402
from dualquant.config.models import ExecutionMode  # noqa: E402
from dualquant.data.mexc import MexcPublicClient  # noqa: E402
from dualquant.instruments.specs import load_spec  # noqa: E402
from dualquant.ops.host_check import pin_to  # noqa: E402
from dualquant.paper.feed import MexcSource  # noqa: E402
from dualquant.paper.report import (  # noqa: E402
    evaluate_protocol,
    protocol_markdown,
    summarize,
    to_markdown,
)
from dualquant.paper.session import PaperConfig, PaperSession  # noqa: E402
from dualquant.paper.stream import MexcStream, StreamingMexcSource  # noqa: E402
from dualquant.research.guards import require_guards_intact  # noqa: E402
from dualquant.risk.clock_guard import ClockGuard  # noqa: E402
from dualquant.risk.kill_switch import KillSwitch, PositionPolicy, Scope, WatchdogThread  # noqa: E402
from dualquant.risk.native import native_available  # noqa: E402
from dualquant.risk.portfolio import PortfolioSupervisor  # noqa: E402
from dualquant.simulation.costs import CostScenario  # noqa: E402

_STOP: list[int] = []  # signals received; a list avoids a mutable global


def _stop(signum: int, frame: FrameType | None) -> None:
    _STOP.append(signum)


def _now() -> pd.Timestamp:
    return pd.Timestamp.now(tz="UTC")


def _wait(seconds: float, stream: MexcStream | None, grace_s: float) -> None:
    """Sleep until the deadline or a signal; a new bar on the stream shortens the wait."""
    end = time.monotonic() + seconds
    while not _STOP and time.monotonic() < end:
        step = min(1.0, end - time.monotonic())
        if stream is None:
            time.sleep(step)
        elif stream.bar_opened.wait(step):
            stream.bar_opened.clear()  # the venue opened a new bar: give it the settle grace
            end = min(end, time.monotonic() + grace_s)


def _kill_switch_startup(session: PaperSession, args: argparse.Namespace) -> bool:
    """Apply a requested reset (a named human decision), then show what still blocks entries."""
    if args.reset_kill_switch:
        scope, _, key = args.reset_kill_switch.partition(":")
        try:
            session.reset_kill_switch(Scope(scope), key, args.operator, args.reason)
        except (KeyError, ValueError) as exc:
            print(f"reset refused: {exc}", file=sys.stderr)
            return False
    for trip in session.kill_switch.active:
        print(f"KILL SWITCH ACTIVE {trip.scope}:{trip.key}: {trip.reason} (no new entries)", flush=True)
    return True


def main() -> int:  # noqa: PLR0912, PLR0915 (linear command-line flow)
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", default="PAPER", choices=("PAPER", "SHADOW"))
    parser.add_argument("--strategy", default="trend_ema")
    parser.add_argument("--interval", default="Min5", choices=("Min1", "Min5"))
    parser.add_argument("--scenario", default="DEGRADED", choices=[s.value for s in CostScenario])
    parser.add_argument("--journal", type=Path)
    parser.add_argument("--minutes", type=float, help="stop this process after N minutes")
    parser.add_argument("--cycles", type=int, help="stop this process after N polling cycles")
    parser.add_argument("--poll-s", type=float, default=15.0)
    parser.add_argument(
        "--transport", default="ws", choices=("ws", "rest"), help="book from the WebSocket (REST fallback)"
    )
    parser.add_argument("--finish", action="store_true", help="end the session for good at the stop")
    parser.add_argument("--report", type=Path, help="write the measured-differences summary here")
    parser.add_argument("--cpu", type=int, help="pin the trading loop to this (isolated) core")
    parser.add_argument(
        "--native-risk",
        action="store_true",
        help="check every order with the Rust core as well; any disagreement refuses it",
    )
    parser.add_argument(
        "--reset-kill-switch", metavar="SCOPE:KEY", help="clear one trip, e.g. ENGINE:ENGINE_A_CRYPTO"
    )
    parser.add_argument("--operator", help="who decides the reset (recorded)")
    parser.add_argument("--reason", help="why the reset is safe (recorded)")
    args = parser.parse_args()
    if args.reset_kill_switch and not (args.operator and args.reason):
        parser.error("--reset-kill-switch needs --operator and --reason")

    require_guards_intact(ROOT)
    if args.native_risk and not native_available():
        raise SystemExit("--native-risk: build native/dq_core first (cargo build --release)")
    if args.cpu is not None:
        print(f"pinned to CPU {sorted(pin_to({args.cpu}))}", flush=True)
    cfg = load_config(ROOT / "config")
    mode = ExecutionMode(args.mode)
    journal = args.journal or ROOT / f"reports/paper/{mode}_{args.strategy}_BTC_USDT_{args.interval}.jsonl"
    config = PaperConfig(
        mode,
        EngineId.ENGINE_A_CRYPTO,
        args.strategy,
        scenario=CostScenario(args.scenario),
        seed=cfg.global_.seed,
    )
    spec = load_spec(ROOT / "config/instruments/engine_a_mexc_btc_usdt_perp.yaml")
    stream = MexcStream("BTC_USDT", args.interval) if args.transport == "ws" else None
    source = (
        MexcSource(MexcPublicClient(), "BTC_USDT", args.interval)
        if stream is None
        else StreamingMexcSource(MexcPublicClient(), stream.start())
    )

    def alert(a: dict[str, object]) -> None:
        print(json.dumps(a, ensure_ascii=False, default=str), flush=True)

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)
    # one switch for the session, the portfolio supervisor and the clock guard
    switch = KillSwitch(PositionPolicy(cfg.risk_a.kill_switch_positions))
    platform = cfg.risk_platform
    supervisor = PortfolioSupervisor(platform, switch, (str(EngineId.ENGINE_A_CRYPTO),))
    clock_guard = ClockGuard(
        switch, platform.max_clock_error_ns, require_kernel_sync=platform.require_kernel_sync
    )
    session = PaperSession(
        config,
        source,
        spec,
        cfg.risk_a,
        journal,
        clock=_now,
        on_alert=alert,
        kill_switch=switch,
        supervisor=supervisor,
        clock_guard=clock_guard,
        native_risk=args.native_risk,
    )
    kernel = clock_guard.kernel
    print(
        f"clock: kernel {'synchronised' if kernel.synchronized else 'not disciplined'}"
        f" (max error {kernel.max_error_ns} ns, PTP devices {list(kernel.ptp_devices) or 'none'})",
        flush=True,
    )
    clock_guard.check_kernel(_now().value)
    print(f"{mode} session on {source.name}, journal {journal} ({len(session.journal)} records)", flush=True)
    if not _kill_switch_startup(session, args):
        session.close()
        return 2
    watchdog = WatchdogThread(session.heartbeat, lambda: _now().value, period_s=5.0)
    watchdog.start()
    deadline = None if args.minutes is None else time.monotonic() + 60 * args.minutes
    cycles = 0
    try:
        while not _STOP:
            fed = session.cycle()
            cycles += 1
            if fed:
                state = next(reversed(list(session.journal.records("STATE"))))["body"]
                print(
                    f"{_now():%H:%M:%S} +{fed} bar(s), equity {state['equity']}, position {state['net_position']}"
                )
            if args.cycles is not None and cycles >= args.cycles:
                break
            if deadline is not None and time.monotonic() >= deadline:
                break
            # wake shortly after the next bar closes, or at the polling interval if sooner
            now = _now()
            next_close = now.ceil(source.freq) + pd.Timedelta(seconds=config.settle_grace_s + 1)
            wait = min(args.poll_s, max(1.0, (next_close - now).total_seconds()))
            _wait(wait, stream, config.settle_grace_s + 1)
    finally:
        watchdog.stop()
        watchdog.join(timeout=10)
        if stream is not None:
            stream.stop()
            print(f"stream: {stream.stats()}, books served {getattr(source, 'served', None)}")
        if args.finish:
            report = session.finish()
            print(
                f"session finished: net {report.net_pnl} USD, fills {report.fills}, ledger gap {report.ledger_gap}"
            )
        else:
            session.close()
            print("process stopped; the session resumes from its journal on the next start")
    if args.report is not None:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        summary = summarize(journal)
        protocol = ROOT / "research/protocols/PAPER-V1.yaml"
        verdict, results = evaluate_protocol(summary, protocol)
        text = to_markdown(summary) + "\n" + protocol_markdown("PAPER-V1", verdict, results)
        args.report.write_text(text, encoding="utf-8")
        print(f"summary written to {args.report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
