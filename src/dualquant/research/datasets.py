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

    @property
    def description(self) -> str:
        first, last = self.bars.index[0], self.bars.index[-1]
        span = f"{first:%Y-%m-%d %H:%M} → {last:%Y-%m-%d %H:%M} UTC"
        return f"{self.snapshot}: {len(self.bars)} bars of {self.freq}, {span}"


_REAL = {
    "mexc_btc_usdt_min5": ("BTC_USDT_Min5_", pd.Timedelta(minutes=5)),
    "mexc_btc_usdt_min1": ("BTC_USDT_Min1_", pd.Timedelta(minutes=1)),
}
REAL_DATASETS = tuple(_REAL)


def load_real_dataset(name: str, root: Path) -> RealDataset:
    if name not in _REAL:
        raise ValueError(f"unknown dataset {name}; known: {', '.join(REAL_DATASETS)}")
    prefix, freq = _REAL[name]
    manifest = latest_snapshot(root / RAW_MEXC, prefix)
    bars = read_snapshot(manifest)
    funding = read_snapshot(latest_snapshot(root / RAW_MEXC, "BTC_USDT_funding_"))
    series = funding_series(funding, bars.index[0], bars.index[-1] + freq)
    return RealDataset(
        name,
        EngineId.ENGINE_A_CRYPTO,
        "engine_a_mexc_btc_usdt_perp.yaml",
        bars,
        freq,
        series,
        manifest.name.removesuffix(".manifest.json"),
    )
