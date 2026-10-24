"""Experimental unusual-move module (spec §13).

Four layers kept apart, as the spec asks:

- **observation**: a measured quantity with its timestamp, source, quality, quantitative definition
  and empirical confidence (the causal percentile of the value in its own reference window);
- **score**: a number derived from observations (here the robust z of a volume shock);
- **interpretation**: a fixed sentence that never names an actor or an intention;
- **hypothesis**: what a test may accept or reject (``research/hypotheses/H-UNUSUAL_VOLUME.yaml``).

Every statistic is causal: the reference window of bar ``t`` ends at bar ``t - 1``. Trade-level
measures (large trades, aggressor imbalance, book imbalance) are implemented for data that has
them; they are never rebuilt from candles, and neither is open interest.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

import numpy as np
import pandas as pd

MAD_SCALE = 1.4826
INTERPRETATION = (
    "volume inhabituel par rapport à la référence causale de l'actif ; "
    "n'identifie aucun intervenant et ne dit rien de ses intentions"
)


@dataclass(frozen=True, slots=True)
class Observation:
    at: pd.Timestamp  # when the value became known (bar close)
    instrument: str
    source: str
    quality: str  # OK, or why it is weaker (gap in the reference window, stale bar...)
    definition: str
    value: float
    empirical_percentile: float  # share of the reference window at or below the value


def robust_z(x: pd.Series, window: int) -> pd.Series:
    """(x_t - median(W_t)) / (1.4826 * median(|W_t - median(W_t)|)), W_t = x_{t-window..t-1}.

    The window is strictly before ``t`` and must be complete (no missing value); NaN otherwise.
    """
    values = x.to_numpy(dtype=float)
    out = np.full(len(values), np.nan)
    for i in range(window, len(values)):
        ref = values[i - window : i]
        if np.isnan(values[i]) or np.isnan(ref).any():
            continue
        med = np.median(ref)
        mad = np.median(np.abs(ref - med))
        if mad > 0:
            out[i] = (values[i] - med) / (MAD_SCALE * mad)
    return pd.Series(out, index=x.index)


def causal_percentile(x: pd.Series, window: int) -> pd.Series:
    """Share of the previous ``window`` values that are <= x_t (strictly past)."""
    values = x.to_numpy(dtype=float)
    out = np.full(len(values), np.nan)
    for i in range(window, len(values)):
        ref = values[i - window : i]
        ref = ref[~np.isnan(ref)]
        if len(ref) == window and not np.isnan(values[i]):
            out[i] = float(np.mean(ref <= values[i]))
    return pd.Series(out, index=x.index)


def volume_shock(bars: pd.DataFrame, window: int = 720) -> pd.DataFrame:
    """Per bar: robust z of log quote volume and of log range, the bar return and gap quality."""
    vol = pd.Series(np.log(bars["amount_quote"].where(bars["amount_quote"] > 0)), index=bars.index)
    rng = pd.Series(np.log((bars["high"] / bars["low"]).where(bars["low"] > 0)), index=bars.index)
    expected = pd.Timedelta(hours=1)
    gap = bars.index.to_series().diff().ne(expected)
    gap.iloc[0] = False  # the first bar has no predecessor, which is not a gap
    gaps_in_window = gap.astype(int).shift(1).rolling(window, min_periods=1).sum()
    return pd.DataFrame(
        {
            "volume_z": robust_z(vol, window),
            "range_z": robust_z(rng, window),
            "ret": bars["close"] / bars["open"] - 1.0,
            "quality": np.where(gaps_in_window.fillna(0) > 0, "GAPS_IN_REFERENCE", "OK"),
        },
        index=bars.index,
    )


def events(shock: pd.DataFrame, threshold: float, min_gap: pd.Timedelta) -> pd.DataFrame:
    """Bars with ``volume_z >= threshold``, keeping the first of any cluster within ``min_gap``."""
    hits = shock[(shock["volume_z"] >= threshold) & (shock["quality"] == "OK") & (shock["ret"] != 0)]
    keep: list[pd.Timestamp] = []
    for t in hits.index:
        if not keep or t - keep[-1] >= min_gap:
            keep.append(t)
    return hits.loc[keep]


def time_to_normal(
    shock: pd.DataFrame, at: pd.Timestamp, level: float = 1.0, max_bars: int = 168
) -> int | None:
    """Bars after ``at`` until ``volume_z`` falls below ``level`` (None if not within ``max_bars``)."""
    after = shock.loc[shock.index > at, "volume_z"].iloc[:max_bars]
    below = np.flatnonzero(after.to_numpy() < level)
    return int(below[0]) + 1 if len(below) else None


def observation(
    shock: pd.DataFrame, pct: pd.Series, at: pd.Timestamp, instrument: str, source: str
) -> Observation:
    return Observation(
        at=at + pd.Timedelta(hours=1),
        instrument=instrument,
        source=source,
        quality=str(shock.at[at, "quality"]),
        definition="robust z of log USDT volume of the 1 h bar vs the 720 previous bars (median, 1.4826 MAD)",
        value=float(shock["volume_z"].loc[at]),
        empirical_percentile=float(pct.get(at, np.nan)),
    )


# trade-level observations (only where real trades exist) --------------------------------------


@dataclass(frozen=True, slots=True)
class Trade:
    ts_ns: int
    price: Decimal
    size: Decimal
    aggressor_buy: bool  # as given by the venue, or inferred by a stated rule


def aggressor_imbalance(trades: Sequence[Trade]) -> float | None:
    """(buy volume - sell volume) / total volume of aggressive trades; None without trades."""
    buy = sum((t.size for t in trades if t.aggressor_buy), Decimal(0))
    total = sum((t.size for t in trades), Decimal(0))
    return None if total == 0 else float((2 * buy - total) / total)


def large_trades(
    trades: Sequence[Trade], reference_sizes: Sequence[Decimal], quantile: float = 0.99
) -> list[Trade]:
    """Trades larger than the ``quantile`` of a strictly earlier reference sample of trade sizes."""
    if not reference_sizes:
        return []
    cut = float(np.quantile([float(s) for s in reference_sizes], quantile))
    return [t for t in trades if float(t.size) > cut]


def book_imbalance(
    bid_sizes: Sequence[Decimal], ask_sizes: Sequence[Decimal], levels: int = 5
) -> float | None:
    """(bid depth - ask depth) / total over the first ``levels`` levels of one book snapshot."""
    b, a = sum(bid_sizes[:levels], Decimal(0)), sum(ask_sizes[:levels], Decimal(0))
    return None if b + a == 0 else float((b - a) / (b + a))
