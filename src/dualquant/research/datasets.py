"""Named real data sets for research runs, loaded from verified snapshots (spec §7, §11)."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

import pandas as pd

from dualquant.common.events import EngineId
from dualquant.data.mexc import funding_series
from dualquant.data.snapshots import latest_snapshot, read_snapshot

RAW_MEXC = Path("data/raw/mexc")


@dataclass(frozen=True, slots=True)
class RealDataset:
    name: str
    engine_id: EngineId
    spec_file: str
    bars: pd.DataFrame
    freq: pd.Timedelta
    funding: tuple[tuple[int, Decimal], ...]
    snapshot: str
    # every observed settlement of the latest funding snapshot; the bars may start before it
    observed_funding: pd.DataFrame | None = None

    def funding_between(
        self, start: pd.Timestamp, end: pd.Timestamp
    ) -> tuple[tuple[int, Decimal], ...] | None:
        """Observed settlements in [start, end], or None when the window is not fully observed."""
        if self.observed_funding is None or start < self.observed_funding.index[0]:
            return None
        return funding_series(self.observed_funding, start, end)

    @property
    def description(self) -> str:
        first, last = self.bars.index[0], self.bars.index[-1]
        span = f"{first:%Y-%m-%d %H:%M} → {last:%Y-%m-%d %H:%M} UTC"
        return f"{self.snapshot}: {len(self.bars)} bars of {self.freq}, {span}"


# name -> (snapshot prefix, bar frequency, symbol, spec file, funding observed over all the bars)
_REAL = {
    "mexc_btc_usdt_min5": ("BTC_USDT_Min5_", pd.Timedelta(minutes=5), "BTC_USDT", "btc", True),
    "mexc_btc_usdt_min1": ("BTC_USDT_Min1_", pd.Timedelta(minutes=1), "BTC_USDT", "btc", True),
    # hourly history reaches back to 2020 while MEXC publishes about 18 months of funding
    "mexc_btc_usdt_min60": ("BTC_USDT_Min60_", pd.Timedelta(hours=1), "BTC_USDT", "btc", False),
    "mexc_eth_usdt_min60": ("ETH_USDT_Min60_", pd.Timedelta(hours=1), "ETH_USDT", "eth", False),
    # cross-asset replication universe (research/hypotheses/H-TSMOM_XASSET.yaml), fixed 2026-10-22
    **{
        f"mexc_{a}_usdt_min60": (
            f"{a.upper()}_USDT_Min60_",
            pd.Timedelta(hours=1),
            f"{a.upper()}_USDT",
            a,
            False,
        )
        for a in ("zec", "sol", "xrp", "near", "avax", "aave", "doge")
    },
}
REAL_DATASETS = tuple(_REAL)


def load_real_dataset(name: str, root: Path) -> RealDataset:
    if name not in _REAL:
        raise ValueError(f"unknown dataset {name}; known: {', '.join(REAL_DATASETS)}")
    prefix, freq, symbol, asset, full_funding = _REAL[name]
    manifest = latest_snapshot(root / RAW_MEXC, prefix)
    bars = read_snapshot(manifest)
    funding = read_snapshot(latest_snapshot(root / RAW_MEXC, f"{symbol}_funding_"))
    series = funding_series(funding, bars.index[0], bars.index[-1] + freq) if full_funding else ()
    return RealDataset(
        name,
        EngineId.ENGINE_A_CRYPTO,
        f"engine_a_mexc_{asset}_usdt_perp.yaml",
        bars,
        freq,
        series,
        manifest.name.removesuffix(".manifest.json"),
        funding,
    )
