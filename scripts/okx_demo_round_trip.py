"""One order round trip on OKX Demo Trading through the full LIVE path (spec §0.3 TESTNET).

Demo money only: the adapter runs in ``TESTNET`` (header ``x-simulated-trading: 1``) with keys from
``OKX_DEMO_API_KEY``, ``OKX_DEMO_SECRET`` and ``OKX_DEMO_PASSPHRASE`` (create them on okx.com:
Trade > Demo Trading > Personal Center > Demo Trading API). Production keys are never read.

Steps: promote SHADOW -> TESTNET with the pinned software-test evidence, reconcile (baseline,
clock skew), place one post-only buy 0.5 % under the best bid (it should rest, not fill), query
it, cancel it, reconcile again, pause and return to SHADOW. Everything goes to a hash-chained
journal under data/live/ and a summary is printed. Exit status 0 only when every step succeeded
and both reconciliations were clean.

    python scripts/okx_demo_round_trip.py --evidence reports/pytest.txt --operator roi
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from dataclasses import asdict
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dualquant.common.events import EngineId, Side  # noqa: E402
from dualquant.config.loader import load_config  # noqa: E402
from dualquant.live.modes import (  # noqa: E402
    Environment,
    Evidence,
    ExecutionMode,
    GateEvidence,
    LivePolicy,
    ModeController,
)
from dualquant.live.okx import BASE_URL, USER_AGENT, OkxCredentials, OkxExecution  # noqa: E402
from dualquant.live.router import AccountAuthorization, LiveIntent, LiveRouter, RouterSettings  # noqa: E402
from dualquant.paper.journal import Journal  # noqa: E402
from dualquant.risk.kill_switch import KillSwitch, PositionPolicy, RejectWindow  # noqa: E402
from dualquant.risk.risk_engine import AccountState, OrderIntent, RiskEngine  # noqa: E402

ENGINE = EngineId.ENGINE_A_CRYPTO


def best_bid(inst: str) -> Decimal:
    url = f"{BASE_URL}/api/v5/market/ticker?" + urllib.parse.urlencode({"instId": inst})
    req = urllib.request.Request(url, headers={"x-simulated-trading": "1", "User-Agent": USER_AGENT})  # noqa: S310 (fixed https host)
    with urllib.request.urlopen(req, timeout=5) as resp:  # noqa: S310
        doc = json.loads(resp.read())
    return Decimal(doc["data"][0]["bidPx"])


def code_version() -> str:
    out = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True)  # noqa: S607
    return out.stdout.strip()


def main() -> int:  # noqa: PLR0915 (a linear script: one step after the other)
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--instrument", default="BTC-USDT-SWAP")
    ap.add_argument("--evidence", type=Path, required=True, help="software test report (SOFTWARE_TESTS)")
    ap.add_argument("--operator", required=True)
    ap.add_argument("--trade-mode", default="cross")
    args = ap.parse_args()

    cfg = load_config(ROOT / "config")
    limits = cfg.risk_a
    now = time.time_ns
    version = code_version()
    out = ROOT / "data" / "live"
    journal = Journal(out / f"okx_demo_{time.strftime('%Y%m%dT%H%M%S')}.jsonl")
    summary: dict[str, object] = {"code_version": version, "journal": str(journal.path)}
    try:
        controller = ModeController(LivePolicy(version), journal, ROOT)
        adapter = OkxExecution(Environment.TESTNET, OkxCredentials.from_env(Environment.TESTNET))
        evidence = args.evidence.resolve()
        digest = hashlib.sha256(evidence.read_bytes()).hexdigest()
        gate = GateEvidence(version, (Evidence("SOFTWARE_TESTS", str(evidence.relative_to(ROOT)), digest),))
        controller.transition(ExecutionMode.TESTNET, args.operator, "OKX demo round trip", now(), gate=gate)
        router = LiveRouter(
            authorization=AccountAuthorization(
                "dualquant",
                "okx-demo",
                "OKX",
                frozenset({Environment.TESTNET}),
                True,
                frozenset({args.instrument}),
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
        first = router.reconcile(now())
        summary["reconcile_before"] = {
            "clean": first.clean,
            "divergences": first.divergences,
            "skew_ns": first.clock_skew_ns,
        }
        if not first.clean:
            return 1
        # The adapter trades net mode only; a demo account opened in long/short mode refuses every
        # order without posSide (51000). Clean reconcile above = no position and no pending order,
        # the condition OKX sets for the switch.
        mode = adapter.account_config()
        summary["account"] = {"acctLv": mode["acctLv"], "posMode": mode["posMode"]}
        if mode["posMode"] != "net_mode":
            adapter.set_net_mode()
            summary["account"]["posMode_after"] = adapter.account_config()["posMode"]
        rules = adapter.instrument_rules(args.instrument)
        bid = best_bid(args.instrument)
        price = rules.passive_price(bid * Decimal("0.995"), Side.BUY)
        size = rules.min_size
        equity = adapter.total_equity_usd()
        t = now()
        account = AccountState(ENGINE, equity, equity, equity, 0, Decimal(0), 0, t)
        risk = OrderIntent(
            ENGINE,
            args.instrument,
            Side.BUY,
            size * rules.contract_value,
            price,
            rules.passive_price(price * Decimal("0.99"), Side.BUY),
            Decimal("0.0005"),
            reference_price=bid,
        )
        intent = LiveIntent(
            ENGINE, args.instrument, Side.BUY, size, price, "post_only", False, "demo round trip", risk
        )
        res = router.submit(intent, account, t)
        summary["submit"] = {
            "ok": res.ok,
            "code": res.reason_code,
            "detail": res.detail,
            "price": str(price),
            "size": str(size),
        }
        if res.value is None:
            return 1
        cid = res.value.client_order_id
        time.sleep(1.0)
        order = router.refresh(cid, now())
        summary["after_query"] = order.state.value
        cancel = router.cancel(cid, now())
        summary["cancel"] = {
            "ok": cancel.ok,
            "code": cancel.reason_code,
            "state": router.orders[cid].state.value,
        }
        last = router.reconcile(now())
        summary["reconcile_after"] = {"clean": last.clean, "divergences": last.divergences}
        controller.transition(ExecutionMode.LIVE_PAUSED, args.operator, "round trip done", now())
        if router.venue_flat and last.clean:
            controller.transition(
                ExecutionMode.SHADOW,
                args.operator,
                "round trip done",
                now(),
                venue_flat=True,
                reconciled=True,
            )
        summary["final_mode"] = controller.mode.value
        summary["history"] = [asdict(h) for h in router.orders[cid].history]
        return 0 if cancel.ok and last.clean and router.orders[cid].terminal else 1
    finally:
        journal.close()
        print(json.dumps(summary, indent=1, default=str))


if __name__ == "__main__":
    raise SystemExit(main())
