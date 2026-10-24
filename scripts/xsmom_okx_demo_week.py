"""Weekly forward test of the H-XSMOM_WEEKLY long-only rule on OKX Demo Trading (demo money only).

Pre-registered in ``research/hypotheses/H-XSMOM_WEEKLY_OKX_DEMO.yaml`` before the first run. Once
per week, at Monday 00:00 UTC: rank the 9 perpetuals by their 28-day return (close of the hourly
bar opened Sunday 23:00 against the close 28 days earlier, OKX production candles), hold the top 3
whose return is positive at 1/3 of a fixed capital each, the rest in USDT. The development test of
this exact rule (MEXC, 2020-2025) is in ``docs/research/XSMOM_WEEKLY_MEXC.md``.

Execution goes through the full LIVE path (mode controller, risk engine, kill switch, router,
reconciliation, hash-chained journal) in ``TESTNET``: reductions are reduce-only market orders,
increases are IOC limits collared 0.2 % through the touch, and every held position carries a
mark-price stop 35 % under its average price (whole position, cancelled by OKX when the position is
closed): the risk engine refuses an entry without an exit scenario, the backtest had none, so the
stop sits far enough to fire only in a crash. The capital is 200 USD so each position stays under
the protected 100 USD per-order notional. The run is idempotent: run twice in the same week, the
second finds the targets already held and sends nothing. Outside the 6 h after the Monday open it
trades nothing and says so, unless ``--join`` is given: the account then takes the positions the
rule holds for the CURRENT week (ranking of this week's Monday, unchanged until the next one), which
is how a first run joins the strategy mid-week. The signal never uses a close after its Monday.

    python scripts/xsmom_okx_demo_week.py --evidence reports/pytest.txt --operator roi
"""

from __future__ import annotations

import argparse
import hashlib
import json
import time
import urllib.parse
import urllib.request
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from okx_demo_round_trip import ENGINE, ROOT, code_version  # same folder: scripts/

from dualquant.common.events import Side
from dualquant.config.loader import load_config
from dualquant.live.modes import (
    Environment,
    Evidence,
    ExecutionMode,
    GateEvidence,
    LivePolicy,
    ModeController,
)
from dualquant.live.okx import BASE_URL, USER_AGENT, OkxCredentials, OkxExecution
from dualquant.live.router import AccountAuthorization, LiveIntent, LiveRouter, RouterSettings
from dualquant.live.venue import VenueError
from dualquant.paper.journal import Journal
from dualquant.research.xsmom import rank_targets
from dualquant.risk.kill_switch import KillSwitch, PositionPolicy, RejectWindow
from dualquant.risk.risk_engine import AccountState, OrderIntent, RiskEngine

UNIVERSE = ("BTC", "ETH", "SOL", "XRP", "DOGE", "AVAX", "NEAR", "AAVE", "ZEC")
INSTRUMENTS = tuple(f"{c}-USDT-SWAP" for c in UNIVERSE)
CAPITAL_USD = Decimal("200")
TOP_K = 3
LOOKBACK = timedelta(days=28)
MAX_LATE = timedelta(hours=6)
MAX_BAR_STALENESS = timedelta(hours=3)
STOP_FRACTION = Decimal("0.35")
COLLAR = Decimal("0.002")
TAKER_FEE = Decimal("0.0005")
ALGO_PREFIX = "dqs"


def _get(path: str, params: dict[str, str], *, demo: bool) -> list[Any]:
    url = f"{BASE_URL}{path}?" + urllib.parse.urlencode(params)
    headers = {"User-Agent": USER_AGENT} | ({"x-simulated-trading": "1"} if demo else {})
    req = urllib.request.Request(url, headers=headers)  # noqa: S310 (fixed https host)
    with urllib.request.urlopen(req, timeout=10) as resp:  # noqa: S310
        doc = json.loads(resp.read())
    if str(doc.get("code")) != "0":
        raise RuntimeError(f"{path} {params}: {doc.get('code')} {doc.get('msg')}")
    return list(doc.get("data") or [])


def monday_anchor(now: datetime) -> datetime:
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return day - timedelta(days=day.weekday())


def hourly_close(inst: str, bar_open: datetime) -> tuple[datetime, Decimal] | None:
    """Close of the production hourly bar opened at ``bar_open`` (or the last one within 3 h)."""
    ms = int(bar_open.timestamp() * 1000)
    rows = _get(
        "/api/v5/market/history-candles",
        {"instId": inst, "bar": "1H", "after": str(ms + 1), "limit": "1"},
        demo=False,
    )
    if not rows or str(rows[0][8]) != "1":  # [ts, o, h, l, c, vol, volCcy, volCcyQuote, confirm]
        return None
    at = datetime.fromtimestamp(int(rows[0][0]) / 1000, UTC)
    if not bar_open - MAX_BAR_STALENESS <= at <= bar_open:
        return None
    return at, Decimal(str(rows[0][4]))


def scores_at(anchor: datetime) -> tuple[dict[str, float], dict[str, Any]]:
    hour = timedelta(hours=1)
    scores: dict[str, float] = {}
    seen: dict[str, Any] = {}
    for inst in INSTRUMENTS:
        now_c = hourly_close(inst, anchor - hour)
        then_c = hourly_close(inst, anchor - hour - LOOKBACK)
        seen[inst] = {
            "now": None if now_c is None else [now_c[0].isoformat(), str(now_c[1])],
            "then": None if then_c is None else [then_c[0].isoformat(), str(then_c[1])],
        }
        if now_c is not None and then_c is not None and then_c[1] > 0:
            scores[inst] = float(now_c[1] / then_c[1] - 1)
    return scores, seen


def touch(inst: str) -> tuple[Decimal, Decimal]:
    row = _get("/api/v5/market/ticker", {"instId": inst}, demo=True)[0]
    return Decimal(row["bidPx"]), Decimal(row["askPx"])


def wait_terminal(router: LiveRouter, cid: str) -> Any:
    order = router.orders[cid]
    for _ in range(20):
        time.sleep(0.5)
        order = router.refresh(cid, time.time_ns())
        if order.terminal:
            break
    return order


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--evidence", type=Path, required=True, help="software test report (SOFTWARE_TESTS)")
    ap.add_argument("--operator", required=True)
    ap.add_argument("--trade-mode", default="cross")
    ap.add_argument("--join", action="store_true", help="trade the current week's targets outside the window")
    return ap.parse_args()


def build(args: argparse.Namespace, journal: Journal) -> tuple[OkxExecution, ModeController, LiveRouter]:
    version = code_version()
    limits = load_config(ROOT / "config").risk_a
    now = time.time_ns
    controller = ModeController(LivePolicy(version), journal, ROOT)
    adapter = OkxExecution(Environment.TESTNET, OkxCredentials.from_env(Environment.TESTNET))
    evidence = args.evidence.resolve()
    digest = hashlib.sha256(evidence.read_bytes()).hexdigest()
    gate = GateEvidence(version, (Evidence("SOFTWARE_TESTS", str(evidence.relative_to(ROOT)), digest),))
    controller.transition(ExecutionMode.TESTNET, args.operator, "xsmom weekly forward test", now(), gate=gate)
    router = LiveRouter(
        authorization=AccountAuthorization(
            "dualquant", "okx-demo", "OKX", frozenset({Environment.TESTNET}), True, frozenset(INSTRUMENTS)
        ),
        adapter=adapter,
        controller=controller,
        risk=RiskEngine(ENGINE, limits),
        kill_switch=KillSwitch(PositionPolicy(limits.kill_switch_positions)),
        journal=journal,
        settings=RouterSettings(trade_mode=args.trade_mode),
        rejects=RejectWindow(limits.max_order_rejects, limits.reject_window_ns),
        session_start_ns=now(),
    )
    return adapter, controller, router


def account_state(adapter: OkxExecution, held: dict[str, Decimal], marks: dict[str, Decimal]) -> AccountState:
    equity = adapter.total_equity_usd()
    gross = Decimal(0)
    for inst, ct in held.items():
        gross += abs(ct) * adapter.instrument_rules(inst).contract_value * marks.get(inst, Decimal(0))
    n_open = sum(1 for v in held.values() if v != 0)
    return AccountState(ENGINE, equity, equity, equity, n_open, gross, 0, time.time_ns())


def rebalance(  # noqa: PLR0915 (one pass over the instruments, sells before buys)
    adapter: OkxExecution, router: LiveRouter, targets: dict[str, float], summary: dict[str, Any]
) -> bool:
    held = {p.instrument_id: p.size for p in adapter.positions()}
    marks: dict[str, Decimal] = {}
    plan: dict[str, dict[str, str]] = {}
    for inst in INSTRUMENTS:
        have = held.get(inst, Decimal(0))
        usd = CAPITAL_USD * Decimal(str(targets.get(inst, 0.0)))
        if usd == 0 and have == 0:
            continue
        row = {"held": str(have), "target_usd": str(usd.quantize(Decimal("0.01")))}
        plan[inst] = row
        try:
            rules = adapter.instrument_rules(inst)
        except VenueError as exc:  # listed in production, absent from the demo venue (ZEC, 2026-10-24)
            row |= {
                "target": str(have),
                "skipped": f"not tradable on OKX demo ({exc.venue_code}): slot in USDT",
            }
            continue
        bid, ask = touch(inst)
        mid = (bid + ask) / 2
        marks[inst] = mid
        want = rules.size(usd / (mid * rules.contract_value))
        row["target"] = str(want if want >= rules.min_size else Decimal(0))
    summary["plan"] = plan
    ok = True
    # reductions first: they free margin and never need the entry checks
    for inst, row in plan.items():
        delta = Decimal(row["target"]) - Decimal(row["held"])
        if delta >= 0:
            continue
        rules = adapter.instrument_rules(inst)
        size = -delta
        risk = OrderIntent(
            ENGINE,
            inst,
            Side.SELL,
            size * rules.contract_value,
            marks[inst],
            None,
            TAKER_FEE,
            True,
            marks[inst],
        )
        intent = LiveIntent(ENGINE, inst, Side.SELL, size, None, "market", True, "xsmom weekly: reduce", risk)
        res = router.submit(intent, account_state(adapter, held, marks), time.time_ns())
        row["sell"] = (
            res.reason_code
            if res.value is None
            else wait_terminal(router, res.value.client_order_id).state.value
        )
        ok &= res.value is not None
    for inst, row in plan.items():
        delta = Decimal(row["target"]) - Decimal(row["held"])
        if delta <= 0:
            continue
        rules = adapter.instrument_rules(inst)
        if not router.reconcile(time.time_ns()).clean:
            summary["refused"] = f"reconcile not clean before buying {inst}"
            return False
        held = {p.instrument_id: p.size for p in adapter.positions()}
        bid, ask = touch(inst)
        mid = (bid + ask) / 2
        price = rules.passive_price(ask * (1 + COLLAR), Side.BUY)
        stop = rules.passive_price(price * (1 - STOP_FRACTION), Side.BUY)
        risk = OrderIntent(
            ENGINE, inst, Side.BUY, delta * rules.contract_value, price, stop, TAKER_FEE, False, mid
        )
        intent = LiveIntent(
            ENGINE, inst, Side.BUY, delta, price, "ioc", False, "xsmom weekly: top-3 entry", risk
        )
        res = router.submit(intent, account_state(adapter, held, marks | {inst: mid}), time.time_ns())
        if res.value is None:
            row["buy"] = f"{res.reason_code}: {res.detail}"
            ok = False
            continue
        order = wait_terminal(router, res.value.client_order_id)
        row["buy"] = f"{order.state.value} {order.filled_qty}@{order.avg_price}"
        ok &= order.terminal
    return ok


def protect(
    adapter: OkxExecution, journal: Journal, args: argparse.Namespace, summary: dict[str, Any]
) -> bool:
    """One stop per held instrument, re-placed at 35 % under the current average price."""
    stamp = datetime.now(UTC).strftime("%m%d%H%M")
    held = {p.instrument_id: p for p in adapter.positions()}
    ok = True
    stops: dict[str, str] = {}
    tradable = [k for k, v in summary.get("plan", {}).items() if "skipped" not in v]
    for inst in tradable:
        ours = [
            s["algo_id"] for s in adapter.pending_stops(inst) if s["client_algo_id"].startswith(ALGO_PREFIX)
        ]
        adapter.cancel_stops(inst, ours)
        pos = held.get(inst)
        if pos is None or pos.size <= 0 or pos.avg_price is None:
            continue
        rules = adapter.instrument_rules(inst)
        trigger = rules.passive_price(pos.avg_price * (1 - STOP_FRACTION), Side.BUY)
        cid = ALGO_PREFIX + inst.split("-")[0] + stamp
        try:
            algo_id = adapter.place_position_stop(inst, Side.SELL, trigger, cid, args.trade_mode)
        except Exception as exc:  # recorded and reported: a held position without its stop fails the run
            stops[inst] = f"FAILED {type(exc).__name__}: {exc}"
            ok = False
            continue
        stops[inst] = f"{trigger} ({algo_id})"
        journal.append(
            "LIVE_STOP",
            {"instrument_id": inst, "trigger": str(trigger), "algo_id": algo_id, "client_algo_id": cid},
        )
    summary["stops"] = stops
    return ok


def main() -> int:
    args = parse_args()
    out = ROOT / "data" / "live"
    journal = Journal(out / f"xsmom_okx_demo_{time.strftime('%Y%m%dT%H%M%S')}.jsonl")
    summary: dict[str, Any] = {"code_version": code_version(), "journal": str(journal.path)}
    try:
        now = datetime.now(UTC)
        anchor = monday_anchor(now)
        summary["week"] = anchor.isoformat()
        late = now - anchor > MAX_LATE
        summary["joined_mid_week"] = late and args.join
        if late and not args.join:
            summary["status"] = "outside the rebalance window (Monday 00:00-06:00 UTC); nothing traded"
            return 0
        scores, seen = scores_at(anchor)
        summary["closes"] = seen
        summary["scores"] = {k: round(v, 6) for k, v in sorted(scores.items(), key=lambda kv: -kv[1])}
        if len(scores) < len(INSTRUMENTS):
            summary["status"] = "missing closes: nothing traded this week"
            return 1
        targets = rank_targets(scores, TOP_K, allow_short=False)
        summary["targets"] = targets
        adapter, controller, router = build(args, journal)
        first = router.reconcile(time.time_ns())
        summary["reconcile_before"] = {"clean": first.clean, "divergences": first.divergences}
        if not first.clean:
            return 1
        if adapter.account_config()["posMode"] != "net_mode":
            adapter.set_net_mode()
        summary["equity_usd"] = str(adapter.total_equity_usd())
        traded = rebalance(adapter, router, targets, summary)
        protected = protect(adapter, journal, args, summary)
        last = router.reconcile(time.time_ns())
        summary["reconcile_after"] = {"clean": last.clean, "divergences": last.divergences}
        summary["positions_after"] = {p.instrument_id: str(p.size) for p in adapter.positions()}
        controller.transition(
            ExecutionMode.LIVE_PAUSED, args.operator, "weekly rebalance done", time.time_ns()
        )
        summary["final_mode"] = controller.mode.value
        summary["status"] = "done" if traded and protected and last.clean else "done with problems"
        return 0 if traded and protected and last.clean else 1
    finally:
        journal.close()
        print(json.dumps(summary, indent=1, default=str))


if __name__ == "__main__":
    raise SystemExit(main())
