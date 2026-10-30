from dataclasses import replace

import numpy as np

from dualquant.simulation.allin_compound import SEC, AllInRule, lots_for, run_attempt

RULE = AllInRule(deposit_usd=20.0, leverage=2000.0, margin_use=0.9, lookback_s=60.0, target_usd_per_oz=1.0)


def ticks(mids: list[float], spread: float = 0.2) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    t = np.arange(len(mids), dtype=np.int64) * 10 * SEC
    m = np.array(mids)
    return t, m - spread / 2, m + spread / 2


def test_lot_size_uses_ninety_percent_of_the_margin() -> None:
    assert lots_for(20.0, 4000.0, RULE) == 0.09  # 20 x 0.9 x 2000 / 400 000 = 0.09 lot
    assert lots_for(1.0, 4000.0, RULE) == 0.0


def test_a_win_is_reinvested_and_the_goal_stops_the_attempt() -> None:
    t, b, a = ticks([4000.0] * 4 + [4001.0, 4002.0] + [4003.5 + k for k in range(200)])
    out = run_attempt(t, b, a, 6, replace(RULE, goal_usd=50.0))
    assert out.outcome == "goal" and out.equity_usd >= 50.0 and out.trades >= 2


def test_a_small_move_against_wipes_the_account() -> None:
    # long after a rise, then -2.5 $/oz: 9 oz x 2.5 = 22.5 > 20 USD
    t, b, a = ticks([4000.0] * 4 + [4001.0, 4002.0, 4001.0, 3999.5, 3998.0])
    out = run_attempt(t, b, a, 6, RULE)
    assert out.outcome == "wiped" and out.equity_usd == 0.0
