import numpy as np

from dualquant.simulation.basket_scalp import SEC, BasketRule, replay_basket


def ticks(mids: list[float], spread: float = 0.1, step_s: float = 1.0):
    t = (np.arange(len(mids)) * step_s * SEC).astype(np.int64)
    m = np.asarray(mids, dtype=float)
    return t, m - spread / 2, m + spread / 2


def test_a_rising_market_closes_long_baskets_at_the_target():
    t, bid, ask = ticks([4000 + 0.05 * k for k in range(400)])
    res = replay_basket(t, bid, ask, BasketRule(lookback_s=10, add_every_s=1))
    assert res.baskets > 0 and res.wins == res.baskets and res.stops == 0
    assert res.equity_usd > 100.0
    assert all(pnl >= 2.0 for _, pnl in res.closes)


def test_a_reversal_hits_the_stop_and_loses_it():
    up = [4000 + 0.05 * k for k in range(30)]
    down = [up[-1] - 0.5 * k for k in range(1, 60)]
    t, bid, ask = ticks(up + down)
    res = replay_basket(t, bid, ask, BasketRule(lookback_s=10, add_every_s=1, target_usd=50.0))
    assert res.stops >= 1
    assert res.closes[0][1] <= -10.0  # the long basket opened in the rise is stopped in the fall


def test_without_stop_a_long_trend_against_the_basket_stops_out_the_account():
    up = [4000 + 0.05 * k for k in range(30)]
    down = [up[-1] - 1.0 * k for k in range(1, 300)]
    t, bid, ask = ticks(up + down)
    rule = BasketRule(lookback_s=10, add_every_s=1, target_usd=1000.0, stop_usd=None)
    res = replay_basket(t, bid, ask, rule)
    assert res.stop_outs >= 1
    assert res.closes[0][1] < -50.0  # most of the 100 USD is gone before the broker closes it


def test_commission_is_charged_per_lot_at_the_close():
    t, bid, ask = ticks([4000 + 0.05 * k for k in range(400)])
    free = replay_basket(t, bid, ask, BasketRule(lookback_s=10, add_every_s=1))
    paid = replay_basket(t, bid, ask, BasketRule(lookback_s=10, add_every_s=1, commission_per_lot_rt=7.0))
    assert paid.commission_usd > 0
    assert paid.equity_usd < free.equity_usd
