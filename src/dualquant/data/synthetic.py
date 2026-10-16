"""Deterministic synthetic data (spec §23 Phase 3, rule 5).

Synthetic frames are for software tests only. Every frame carries ``attrs["synthetic"] = True``
and the storage layer records that flag; reports must exclude them from market claims.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from dualquant.common.deterministic import SeedRegistry


def random_walk_bars(
    seeds: SeedRegistry,
    component: str,
    *,
    start: str,
    periods: int,
    freq: str,
    start_price: float,
    vol_per_bar: float,
) -> pd.DataFrame:
    if periods <= 0 or start_price <= 0 or vol_per_bar <= 0:
        raise ValueError("periods, start_price and vol_per_bar must be positive")
    rng = seeds.generator(component)
    close = start_price * np.exp(np.cumsum(rng.normal(0.0, vol_per_bar, periods)))
    open_ = np.concatenate([[start_price], close[:-1]])
    wick = np.abs(rng.normal(0.0, vol_per_bar / 2, periods)) * close
    frame = pd.DataFrame(
        {
            "open": open_,
            "high": np.maximum(open_, close) + wick,
            "low": np.minimum(open_, close) - wick,
            "close": close,
            "volume": rng.uniform(1.0, 10.0, periods),
        },
        index=pd.date_range(start, periods=periods, freq=freq, tz="UTC", name="bar_open_time"),
    )
    frame.attrs["synthetic"] = True
    frame.attrs["generator"] = f"random_walk_bars:{component}:seed={seeds.seed_for(component)}"
    return frame
