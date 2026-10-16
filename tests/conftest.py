from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from dualquant.common.events import EngineId, EventType, MarketEvent
from dualquant.config.loader import load_config
from dualquant.config.models import DualQuantConfig

ROOT = Path(__file__).resolve().parents[1]
MINUTE_NS = 60_000_000_000


@pytest.fixture(scope="session")
def config() -> DualQuantConfig:
    return load_config(ROOT / "config")


def make_event(**overrides: object) -> MarketEvent:
    base: dict[str, object] = {
        "engine_id": EngineId.ENGINE_A_CRYPTO,
        "venue": "BINANCE",
        "instrument_id": "BTCUSDT-PERP",
        "instrument_type": "CRYPTO_PERPETUAL",
        "event_type": EventType.BAR,
        "event_time": 10 * MINUTE_NS,
        "received_time": 11 * MINUTE_NS,
        "available_time": 11 * MINUTE_NS,
        "ingestion_time": 11 * MINUTE_NS,
        "sequence": 0,
        "time_precision_ns": MINUTE_NS,
        "price": Decimal("60000.5"),
        "quantity": Decimal("1.5"),
        "currency": "USDT",
        "provider": "SYNTHETIC",
        "source_id": "unit",
        "dataset_id": "SYNTH_A",
        "synthetic": True,
    }
    base.update(overrides)
    return MarketEvent(**base)  # type: ignore[arg-type]
