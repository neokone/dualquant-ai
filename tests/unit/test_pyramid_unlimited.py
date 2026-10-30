import numpy as np

from dualquant.simulation.pyramid_unlimited import SEC, PyramidRule, run_pyramid


def ticks(mids: list[float], spread: float = 0.1) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    t = np.arange(len(mids), dtype=np.int64) * 10 * SEC
    m = np.array(mids)
    return t, m - spread / 2, m + spread / 2


def test_adds_only_on_gain_and_reaches_the_goal_on_a_rally() -> None:
    t, b, a = ticks([4000.0] * 4 + [4000.0 + 0.5 * k for k in range(1, 200)])
    out, eq, _ = run_pyramid(t, b, a, 6, PyramidRule(goal_usd=100.0))
    assert out == "goal" and eq >= 100.0


def test_half_a_dollar_against_the_first_position_wipes_five_dollars() -> None:
    t, b, a = ticks([4000.0] * 4 + [4001.0, 4002.0, 4001.6, 4001.4, 4001.0])
    out, eq, _ = run_pyramid(t, b, a, 6, PyramidRule())
    assert out == "wiped" and eq == 0.0
