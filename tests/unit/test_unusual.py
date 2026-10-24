from __future__ import annotations

import importlib.util
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from dualquant.research.unusual import (
    Trade,
    aggressor_imbalance,
    book_imbalance,
    causal_percentile,
    events,
    large_trades,
    observation,
    robust_z,
    time_to_normal,
    volume_shock,
)

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("run_unusual", ROOT / "scripts/run_unusual_volume.py")
assert _spec is not None and _spec.loader is not None
study = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(study)


def bars(n: int, seed: int = 1, shocks: dict[int, float] | None = None) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2021-01-01", periods=n, freq="1h", tz="UTC")
    close = 100 * np.exp(np.cumsum(rng.normal(0, 0.003, n)))
    open_ = np.r_[100.0, close[:-1]]
    vol = np.exp(rng.normal(10, 0.3, n))
    for i, mult in (shocks or {}).items():
        vol[i] *= mult
    return pd.DataFrame(
        {
            "open": open_,
            "high": np.maximum(open_, close) * 1.001,
            "low": np.minimum(open_, close) * 0.999,
            "close": close,
            "volume": vol,
            "amount_quote": vol,
        },
        index=idx,
    )


def test_reference_window_is_strictly_past() -> None:
    b = bars(1000)
    z = volume_shock(b, 200)["volume_z"]
    later = b.copy()
    later.iloc[600:, later.columns.get_loc("amount_quote")] *= 50  # change the future only
    z2 = volume_shock(later, 200)["volume_z"]
    pd.testing.assert_series_equal(z.iloc[:600], z2.iloc[:600])
    assert z.iloc[:200].isna().all()  # no full reference window yet
    s = pd.Series(np.arange(10.0))
    assert robust_z(s, 3).iloc[3] == pytest.approx((3 - 1) / (1.4826 * 1))
    assert causal_percentile(s, 3).iloc[5] == 1.0


def test_shocks_become_declustered_events_with_a_return_to_normal() -> None:
    b = bars(1500, shocks={900: 60, 905: 60, 1200: 60})
    shock = volume_shock(b, 720)
    ev = events(shock, 4.0, pd.Timedelta(hours=24))
    assert list(ev.index) == [b.index[900], b.index[1200]]  # 905 is inside the 24 h cluster of 900
    assert time_to_normal(shock, b.index[1200]) == 1
    obs = observation(
        shock, causal_percentile(np.log(b["amount_quote"]), 720), b.index[900], "BTC_USDT.MEXC", "mexc"
    )
    assert (
        obs.at == b.index[900] + pd.Timedelta(hours=1)
        and obs.empirical_percentile == 1.0
        and obs.quality == "OK"
    )


def test_gaps_in_the_reference_window_are_flagged() -> None:
    b = bars(1000).drop(index=pd.date_range("2021-01-10", periods=5, freq="1h", tz="UTC"))
    shock = volume_shock(b, 100)
    assert (shock["quality"] == "GAPS_IN_REFERENCE").any() and (shock["quality"] == "OK").any()


def test_trade_level_observations() -> None:
    ts = [
        Trade(i, Decimal(100), Decimal(s), buy)
        for i, (s, buy) in enumerate([(1, True), (3, False), (1, True)])
    ]
    assert aggressor_imbalance(ts) == pytest.approx(-0.2)
    assert aggressor_imbalance([]) is None
    assert [t.size for t in large_trades(ts, [Decimal(1)] * 100 + [Decimal(2)])] == [Decimal(3)]
    assert book_imbalance([Decimal(3)] * 5, [Decimal(1)] * 5) == pytest.approx(0.5)


def test_study_region_on_synthetic_bars() -> None:
    spec = SimpleNamespace(
        typical_spread_ticks=Decimal(1), tick_size=Decimal("0.01"), taker_fee=Decimal("0.0004")
    )
    shocks = {i: 80.0 for i in range(800, 4000, 97)}
    data = {"SYN": (bars(4200, seed=3, shocks=shocks), spec, "syn")}
    end = data["SYN"][0].index[-1]
    out = study.region(data, None, end, np.random.default_rng(1))
    assert out["events"] > 20
    cont, rev = out["rules"]["volume_shock_continuation"], out["rules"]["volume_shock_reversal"]
    # continuation and reversal take opposite positions: gross results cancel, both pay the same costs
    # per rule and event at BASE: 100 x 2 x (fee 0.0004 + extra 0.0002 + half tick) + 100 x 3 x 0.0001
    per_event = 2 * (100 * 2 * (0.0004 + 0.0002 + 0.00005) + 100 * 3 * 0.0001)
    both = cont["BASE"]["net_usd"] + rev["BASE"]["net_usd"]
    assert both == pytest.approx(-per_event * out["events"], rel=0.05)
    assert cont["STRESS"]["net_usd"] < cont["BASE"]["net_usd"]
    assert {"q05", "q50", "q95"} <= set(cont["placebo_mean_per_event_DEGRADED"])
    assert sum(v for v in cont["DEGRADED"]["net_by_year"].values()) == pytest.approx(
        cont["DEGRADED"]["net_usd"], abs=0.05
    )
