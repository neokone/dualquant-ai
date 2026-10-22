from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pandas as pd

from dualquant.common.events import EngineId, Side
from dualquant.config.models import DualQuantConfig
from dualquant.risk.risk_engine import AccountState, OrderIntent, RiskEngine, RiskReason


def test_risk_engines_are_bound_to_their_engine(config: DualQuantConfig) -> None:
    gold = RiskEngine(EngineId.ENGINE_B_GOLD, config.risk_b)
    crypto_order = OrderIntent(
        EngineId.ENGINE_A_CRYPTO,
        "BTCUSDT-PERP",
        Side.BUY,
        Decimal("0.0001"),
        Decimal("60000"),
        Decimal("59900"),
        Decimal("0"),
        reference_price=Decimal("60000"),
    )
    crypto_account = AccountState(
        EngineId.ENGINE_A_CRYPTO, Decimal(20), Decimal(20), Decimal(20), 0, Decimal(0), 0, 0
    )
    assert gold.check(crypto_order, crypto_account, 1).reason_code == RiskReason.ENGINE_MISMATCH


def test_engine_configs_do_not_share_objects(config: DualQuantConfig) -> None:
    assert config.engine_a.costs is not config.engine_b.costs
    assert config.risk_a is not config.risk_b
    assert config.engine_a.engine_id != config.engine_b.engine_id


def test_engine_stores_are_separate_libraries(tmp_path: Path) -> None:
    from dualquant.database.store import ArcticMarketDataStore

    a = ArcticMarketDataStore(tmp_path / "store", "engine_a_crypto", pd.Timedelta(minutes=1))
    b = ArcticMarketDataStore(tmp_path / "store", "engine_b_gold", pd.Timedelta(minutes=1))
    assert a.list_datasets() == b.list_datasets() == []
