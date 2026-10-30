import numpy as np

from dualquant.simulation.sweep_pyramid import MIN, SEC, SweepRule, run_sweeps


def ticks(mids: list[float], spread: float = 0.1) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """One tick every 10 s, so six ticks per minute bar."""
    t = np.arange(len(mids), dtype=np.int64) * 10 * SEC
    m = np.array(mids)
    return t, m - spread / 2, m + spread / 2


def sweep_then(after: list[float]) -> list[float]:
    flat = [4000.0] * (21 * 6)  # 21 quiet bars
    sweep = [4000.0, 3998.0, 3999.0, 4000.2, 4000.2, 4000.2]  # breaks the low, closes back above
    return flat + sweep + after


def test_a_rebound_after_the_sweep_reaches_the_target_with_two_adds() -> None:
    t, b, a = ticks(sweep_then([4000.2 + 0.5 * k for k in range(1, 40)]))
    (tr,) = run_sweeps(t, b, a, SweepRule(latency_ms=0.0))
    assert tr.side == 1 and tr.outcome == "target" and tr.units == 3 and tr.pnl_per_oz > 0


def test_a_continuation_is_stopped_at_one_r_plus_costs() -> None:
    t, b, a = ticks(sweep_then([4000.0 - 0.5 * k for k in range(1, 40)]))
    (tr,) = run_sweeps(t, b, a, SweepRule(latency_ms=0.0))
    assert tr.outcome == "stop" and tr.units == 1
    assert tr.pnl_per_oz < -tr.r_usd + 0.5 and tr.pnl_per_oz > -tr.r_usd - 1.0


def test_the_placebo_trades_the_other_way_with_the_same_risk() -> None:
    t, b, a = ticks(sweep_then([4000.2 + 0.5 * k for k in range(1, 40)]))
    (real,) = run_sweeps(t, b, a, SweepRule(latency_ms=0.0))
    (fake,) = run_sweeps(t, b, a, SweepRule(latency_ms=0.0, flip=True))
    assert fake.side == -real.side and abs(fake.r_usd - real.r_usd) < 1e-9 and fake.outcome == "stop"


def test_no_signal_across_a_gap_in_quotes() -> None:
    t, b, a = ticks(sweep_then([4000.2] * 10))
    t = t.copy()
    t[21 * 6 :] += 60 * MIN  # the sweep bar comes an hour after the window
    assert run_sweeps(t, b, a, SweepRule(latency_ms=0.0)) == []
