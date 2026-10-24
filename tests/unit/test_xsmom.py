from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from dualquant.research.xsmom import (
    Costs,
    equal_weight_targets,
    max_drawdown,
    momentum,
    mondays,
    rank_targets,
    simulate,
)

START = pd.Timestamp("2024-01-01", tz="UTC")  # a Monday
H = pd.Timedelta(hours=1)
NO_COST = Costs(0.0, {"A": 0.0, "B": 0.0}, 0.0, 1.0, 0.0)


def frames(prices: dict[str, list[float]]) -> tuple[pd.DataFrame, pd.DataFrame]:
    n = len(next(iter(prices.values())))
    idx = pd.date_range(START - pd.Timedelta(days=30), periods=n, freq="1h", tz="UTC")
    closes = pd.DataFrame(prices, index=idx, dtype=float)
    opens = closes.shift(1).fillna(closes)
    return opens, closes


def flat_and_jump(n: int, before: float, after: float, at: pd.Timestamp, idx0: pd.Timestamp) -> list[float]:
    k = int((at - idx0) / H)
    return [before] * k + [after] * (n - k)


def test_mondays() -> None:
    got = mondays(pd.Timestamp("2024-01-03", tz="UTC"), pd.Timestamp("2024-01-22", tz="UTC"))
    assert got == [pd.Timestamp("2024-01-08", tz="UTC"), pd.Timestamp("2024-01-15", tz="UTC")]
    assert all(t.weekday() == 0 and t.hour == 0 for t in got)


def test_rank_targets() -> None:
    scores = {"a": 0.3, "b": 0.2, "c": 0.1, "d": -0.1, "e": -0.2, "f": -0.3, "g": 0.0}
    ls = rank_targets(scores, 3, allow_short=True)
    assert math.isclose(sum(ls.values()), 0.0, abs_tol=1e-12)
    assert math.isclose(sum(abs(v) for v in ls.values()), 1.0)
    assert set(ls) == {"a", "b", "c", "d", "e", "f"}
    lo = rank_targets({"a": 0.3, "b": 0.2, "c": -0.1, "d": -0.2}, 3, allow_short=False)
    assert lo == {"a": 1 / 3, "b": 1 / 3}  # the third is negative: its part stays in cash
    assert rank_targets({"a": 1.0}, 3, allow_short=True) == {}
    assert equal_weight_targets({"a": 1.0, "b": 2.0}) == {"a": 0.5, "b": 0.5}


def test_momentum_ignores_the_bar_of_the_rebalance() -> None:
    n = 40 * 24
    _, closes = frames({"A": list(np.linspace(100, 200, n)), "B": [100.0] * n})
    t = START + pd.Timedelta(days=7)
    before = momentum(closes, t, pd.Timedelta(days=28), pd.Timedelta(hours=3))
    closes.loc[t:, "A"] = 1e9  # the future must not move the signal
    assert momentum(closes, t, pd.Timedelta(days=28), pd.Timedelta(hours=3)) == before
    assert before["A"] > 0 and before["B"] == 0


def test_long_position_earns_the_move_minus_costs() -> None:
    n = 40 * 24
    idx0 = START - pd.Timedelta(days=30)
    jump = START + pd.Timedelta(days=3)
    opens, closes = frames({"A": flat_and_jump(n, 100.0, 150.0, jump, idx0), "B": [50.0] * n})
    costs = Costs(0.0004, {"A": 0.01, "B": 0.01}, 0.0002, 1.0, 0.0)  # half spread 0.01 at 100 = 1 bp
    end = START + pd.Timedelta(days=7)
    res = simulate(
        opens,
        closes,
        lambda t: {"A": 1.0},
        start=START,
        end=end,
        capital=1000.0,
        costs=costs,
        funding={},
        observed_from=START + pd.Timedelta(days=99),
    )
    # bought 10 units at 100: +500 on the jump, one side of costs on 1000 USD
    assert res.trades == 1 and res.rebalances == 1
    assert math.isclose(res.net, 500.0 - 1000.0 * 0.0007, rel_tol=1e-9)
    assert math.isclose(res.fees, 0.7)


def test_adverse_funding_before_observations_and_observed_after() -> None:
    n = 40 * 24
    opens, closes = frames({"A": [100.0] * n, "B": [100.0] * n})
    end = START + pd.Timedelta(days=1)
    costs = Costs(0.0, {"A": 0.0, "B": 0.0}, 0.0, 2.0, 0.0001)
    targets = {"A": 0.5, "B": -0.5}
    adverse = simulate(
        opens,
        closes,
        lambda t: targets,
        start=START,
        end=end,
        capital=1000.0,
        costs=costs,
        funding={},
        observed_from=end,
    )
    # settlements at 08 and 16 (at 00 the position opens after it): 2 x 2 x 500 USD x 0.01 % x 2
    assert math.isclose(adverse.funding, -2 * 2 * 500 * 0.0001 * 2)
    rates = pd.Series(0.001, index=pd.date_range(START, periods=3, freq="8h", tz="UTC"))
    observed = simulate(
        opens,
        closes,
        lambda t: targets,
        start=START,
        end=end,
        capital=1000.0,
        costs=costs,
        funding={"A": rates, "B": rates},
        observed_from=START,
    )
    # the long pays 0.1 % (x2 in this scenario), the short receives 0.1 % (not multiplied)
    assert math.isclose(observed.funding, 2 * (-500 * 0.001 * 2 + 500 * 0.001))
    with pytest.raises(ValueError, match="no observed funding"):
        simulate(
            opens,
            closes,
            lambda t: targets,
            start=START,
            end=end,
            capital=1000.0,
            costs=costs,
            funding={"A": rates},
            observed_from=START,
        )


def test_missing_execution_bar_defers_the_trade() -> None:
    n = 40 * 24
    opens, closes = frames({"A": [100.0] * n, "B": [100.0] * n})
    opens.loc[START, "A"] = np.nan
    closes.loc[START, "A"] = np.nan
    res = simulate(
        opens,
        closes,
        lambda t: {"A": 1.0, "B": 1.0},
        start=START,
        end=START + pd.Timedelta(days=1),
        capital=1000.0,
        costs=NO_COST,
        funding={},
        observed_from=START + pd.Timedelta(days=9),
    )
    assert res.deferred == 1 and res.trades == 1


def test_max_drawdown() -> None:
    assert max_drawdown(pd.Series([1.0, -3.0, 1.0, 5.0])) == 3.0
