"""Native (Rust) hot path against the Python reference: identical risk verdicts, shared-memory ring.

The library is built by ``cargo build --release --manifest-path native/dq_core/Cargo.toml``.
Without it these tests skip, except when ``DQ_REQUIRE_NATIVE=1`` (set in CI), where a missing
library fails the run.
"""

from __future__ import annotations

import hashlib
import os
import random
import subprocess
import sys
import time
from collections import Counter
from decimal import Decimal
from pathlib import Path

import pytest

from dualquant.common.errors import ConfigurationError
from dualquant.common.events import EngineId, Side
from dualquant.config.models import DualQuantConfig, RiskLimits
from dualquant.risk.native import DualRiskEngine, NativeRiskCore, ShmRing, Unrepresentable, native_available
from dualquant.risk.risk_engine import AccountState, OrderIntent, RiskEngine, RiskReason

if not native_available():
    if os.environ.get("DQ_REQUIRE_NATIVE") == "1":
        pytest.fail("native library required (DQ_REQUIRE_NATIVE=1) but not built", pytrace=False)
    pytest.skip("native library not built", allow_module_level=True)

A, B = EngineId.ENGINE_A_CRYPTO, EngineId.ENGINE_B_GOLD
NOW = 1_792_670_000_000_000_000
D = Decimal


def cents(rng: random.Random, lo: int, hi: int) -> Decimal:
    return D(rng.randint(lo, hi)) / 100


def random_limits(rng: random.Random, base: RiskLimits) -> RiskLimits:
    dd = D(rng.randint(5, 30)) / 100
    daily = min(dd, D(rng.randint(1, 10)) / 100)
    per = min(daily, D(rng.randint(1, 30)) / 1000)
    return base.model_copy(
        update={
            "max_risk_per_position": per,
            "max_daily_loss": daily,
            "max_drawdown": dd,
            "max_leverage": D(rng.randint(1, 20)),
            "max_open_positions": rng.randint(1, 3),
            "max_notional_usd": D(rng.choice([50, 100, 200, 1000])),
            "max_consecutive_losses": rng.randint(1, 5),
            "max_price_deviation": D(rng.randint(1, 30)) / 1000,
        }
    )


def random_case(rng: random.Random, lim: RiskLimits) -> tuple[OrderIntent, AccountState, int]:
    entry = cents(rng, 1, 10_000_000)
    side = rng.choice([Side.BUY, Side.SELL] * 20 + [Side.NONE])
    # reference: absent, exactly at the collar, just beyond it, or anywhere around the entry
    roll = rng.random()
    ref: Decimal | None
    if roll < 0.1:
        ref = None
    elif roll < 0.2:
        ref = entry
        entry = ref * (1 + lim.max_price_deviation * rng.choice([1, -1]))  # exactly at the limit
    elif roll < 0.25:
        ref = entry
        entry = ref * (1 + lim.max_price_deviation) + D("0.00000001")  # one unit beyond
    else:
        ref = (entry * (1 + D(rng.randint(-300, 300)) / 10_000)).quantize(D("0.01"))
        if ref <= 0:
            ref = entry
    gap = entry * D(rng.randint(1, 600)) / 10_000
    stop: Decimal | None = (entry - gap if side is Side.BUY else entry + gap).quantize(D("0.01"))
    roll = rng.random()
    if roll < 0.05:
        stop = None
    elif roll < 0.1:
        stop = entry + gap if side is Side.BUY else entry - gap  # wrong side
        stop = stop.quantize(D("0.01"))
    # quantity aimed at a notional around the limit
    target = lim.max_notional_usd * D(rng.randint(1, 150)) / 100
    qty = max(D("0.000001"), (target / entry).quantize(D("0.000001")))
    if rng.random() < 0.02:
        qty = D(0) if rng.random() < 0.5 else -qty
    fee = D(rng.choice(["0", "0.0001", "0.0004", "0.0005"]))
    sod = cents(rng, -100, 100_000) if rng.random() < 0.02 else cents(rng, 1_000, 100_000)
    loss_pct = D(rng.randint(-200, 1200)) / 10_000
    if rng.random() < 0.1:
        loss_pct = lim.max_daily_loss  # exactly at the daily loss limit
    equity = sod * (1 - loss_pct)  # exact: at most 6 decimals
    peak = max(sod, equity) * (1 + D(rng.randint(0, 1500)) / 10_000)
    peak = peak.quantize(D("0.01"))
    gross = cents(rng, 0, 100_000) if rng.random() < 0.5 else D(0)
    last = NOW - rng.choice([0, 1, lim.max_data_staleness_ns, lim.max_data_staleness_ns + 1, -1])
    engine = A if rng.random() < 0.98 else B
    order = OrderIntent(
        engine,
        "X.SIM",
        side,
        qty,
        entry,
        stop,
        fee,
        reduces_exposure=rng.random() < 0.1,
        reference_price=ref,
    )
    account = AccountState(
        A if rng.random() < 0.99 else B,
        equity,
        sod,
        peak,
        rng.choice([0, 0, 0, 1, 2, 3]),
        gross,
        rng.choice([0, 0, 0, 1, 2, 3, 4, 5]),
        last,
    )
    return order, account, NOW


def test_native_verdicts_match_the_python_reference_exactly(config: DualQuantConfig) -> None:
    rng = random.Random(20261022)
    seen: Counter[str] = Counter()
    cases = 0
    for _ in range(40):
        lim = random_limits(rng, config.risk_a)
        python, native = RiskEngine(A, lim), NativeRiskCore(A, lim)
        for _ in range(1_000):
            order, account, now = random_case(rng, lim)
            reference = python.check(order, account, now)
            try:
                reason, notional, planned = native.check(order, account, now)
            except Unrepresentable:
                continue
            cases += 1
            assert (reference.reason_code if not reference.ok else None) == reason, (order, account)
            if reference.ok:
                assert reference.value is not None
                assert (reference.value.notional, reference.value.planned_loss) == (notional, planned)
            seen[str(reason or "ACCEPTED")] += 1
        native.close()
    assert cases > 35_000
    expected = {r.value for r in RiskReason} - {
        RiskReason.LIMITS_TAMPERED,  # Python only: native limits cannot change after construction
        RiskReason.CHECK_ERROR,  # overflow, covered by the Rust unit tests
        RiskReason.HALTED,  # covered below
    }
    assert expected | {"ACCEPTED"} <= set(seen), sorted(set(expected) - set(seen))


def test_inexact_account_amounts_only_make_native_stricter(config: DualQuantConfig) -> None:
    rng = random.Random(7)
    lim = config.risk_a
    python, native = RiskEngine(A, lim), NativeRiskCore(A, lim)
    for _ in range(5_000):
        order, account, now = random_case(rng, lim)
        jitter = D(rng.randint(-(10**6), 10**6)).scaleb(-14)  # below 10^-8
        account = AccountState(
            account.engine_id,
            account.equity + jitter,
            account.start_of_day_equity - jitter,
            account.peak_equity + jitter,
            account.open_positions,
            account.gross_notional + abs(jitter),
            account.consecutive_losses,
            account.last_data_available_ns,
        )
        reference = python.check(order, account, now)
        try:
            reason, _, _ = native.check(order, account, now)
        except Unrepresentable:
            continue
        if not reference.ok:
            assert reason is not None, (order, account)  # never accepts what Python refuses


def _order(qty: str = "0.01", price: str = "2400.00") -> OrderIntent:
    return OrderIntent(
        B, "XAU/USD.SIM", Side.BUY, D(qty), D(price), D("2390.00"), D("0.0001"), reference_price=D(price)
    )


def _account() -> AccountState:
    return AccountState(B, D("100"), D("100"), D("100"), 0, D(0), 0, NOW - 1)


def test_dual_engine_accepts_on_agreement_and_refuses_otherwise(config: DualQuantConfig) -> None:
    dual = DualRiskEngine(B, config.risk_b)
    ok = dual.check(_order(), _account(), NOW)
    assert ok.ok and dual.divergences == 0
    inexact = dual.check(_order(qty="0.000000001"), _account(), NOW)
    assert inexact.reason_code == RiskReason.CHECK_ERROR and "NATIVE_UNREPRESENTABLE" in inexact.detail

    real = dual.native.check
    dual.native.check = lambda *a: (None, D(0), D(0))  # type: ignore[method-assign]
    diverged = dual.check(_order(), _account(), NOW)
    assert diverged.reason_code == RiskReason.CHECK_ERROR and "NATIVE_DIVERGENCE" in diverged.detail
    assert dual.divergences == 1
    dual.native.check = real  # type: ignore[method-assign]

    dual.halt()
    assert dual.check(_order(), _account(), NOW).reason_code == RiskReason.HALTED
    assert dual.native.check(_order(), _account(), NOW)[0] is RiskReason.HALTED


def test_invalid_limits_are_refused_natively(config: DualQuantConfig) -> None:
    bad = config.risk_a.model_copy(update={"max_leverage": D("0.5")})  # bypasses Pydantic validation
    with pytest.raises(ConfigurationError, match="NATIVE_LIMITS_REFUSED"):
        NativeRiskCore(A, bad)


PRODUCER = """
import hashlib, sys
from pathlib import Path
from dualquant.risk.native import ShmRing
ring = ShmRing(Path(sys.argv[1]), ShmRing.PRODUCER)
for i in range(int(sys.argv[2])):
    body = i.to_bytes(8, "little") + hashlib.sha256(str(i).encode()).digest()
    while not ring.push(body):
        pass
ring.close()
"""


def test_ring_between_two_processes_in_order(tmp_path: Path) -> None:
    path = tmp_path / "ring"
    ShmRing.create(path, 256, 64)
    consumer = ShmRing(path, ShmRing.CONSUMER)
    with pytest.raises(ConfigurationError, match="RING_OPEN_FAILED"):
        ShmRing(path, ShmRing.CONSUMER)  # one consumer only
    n = 20_000
    child = subprocess.Popen([sys.executable, "-I", "-c", PRODUCER, str(path), str(n)])
    got, deadline = 0, time.monotonic() + 60
    while got < n:
        msg = consumer.pop()
        if msg is None:
            assert time.monotonic() < deadline and (child.poll() is None or got < n)
            if child.poll() not in (None, 0):
                pytest.fail(f"producer exited with {child.returncode}")
            continue
        assert int.from_bytes(msg[:8], "little") == got
        assert msg[8:] == hashlib.sha256(str(got).encode()).digest()
        got += 1
    assert child.wait(timeout=30) == 0 and consumer.pop() is None
    producer = ShmRing(path, ShmRing.PRODUCER)  # the child released its claim
    with pytest.raises(ConfigurationError, match="RING_PUSH_FAILED"):
        producer.push(b"x" * 65)  # beyond max_message


def test_paper_session_with_native_risk_decides_identically(tmp_path: Path, config: DualQuantConfig) -> None:
    from tests.integration import test_paper as tp

    ds = tp.load_real_dataset("mexc_btc_usdt_min5", tp.ROOT)
    bars = ds.bars.iloc[20_030 : 20_030 + tp.WARMUP + tp.LIVE + 1]
    funding = tp.read_snapshot(tp.latest_snapshot(tp.ROOT / "data/raw/mexc", "BTC_USDT_funding_"))
    results = []
    for native in (False, True):
        clock = tp.Clock(tp._close(bars, tp.WARMUP - 1) + tp.pd.Timedelta(seconds=6))
        session = tp.PaperSession(
            tp._config(),
            tp.ReplaySource(bars, tp.STEP, funding),
            tp.SPEC,
            config.risk_a,
            tmp_path / f"j{native}.jsonl",
            clock=clock,
            native_risk=native,
        )
        tp._drive(session, clock, bars, tp.WARMUP + tp.LIVE)
        results.append(session.finish())
    plain, dual = results
    assert dual.decisions == plain.decisions and dual.fills_digest == plain.fills_digest
    assert plain.decisions.get("ENTRY", 0) >= 3
    assert not any("RISK_CHECK_ERROR" in k for k in dual.decisions)


def test_fix_gateway_with_the_dual_engine(tmp_path: Path, config: DualQuantConfig) -> None:
    from tests.integration.test_fix_gateway import Rig, account, intent

    rig = Rig(tmp_path, config).up()
    rig.gw.risk = rig.risk = DualRiskEngine(B, config.risk_b)
    assert rig.gw.submit(intent(), account(rig.clock)).ok
    rig.pump()
    assert rig.gw.net_position() == D("0.01")
    rig.risk.native.check = lambda *a: (None, D(0), D(0))  # type: ignore[method-assign]
    refused = rig.gw.submit(intent(), account(rig.clock))
    assert refused.reason_code == RiskReason.CHECK_ERROR and "NATIVE_DIVERGENCE" in refused.detail
    rig.pump()
    assert len(rig.lp.orders) == 1  # the refused order never reached the venue
