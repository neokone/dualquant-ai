"""Prototype Phase 1 : backtest Nautilus de bout en bout, un moteur Crypto Futures et un moteur Or.

Données 100 % SYNTHÉTIQUES (marche aléatoire, seed fixée) : vérifie le fonctionnement
logiciel, l'isolation des deux moteurs et le déterminisme. Aucune valeur de performance
de marché ne doit en être tirée.
Usage : python -I scripts/prototypes/phase1_nautilus_two_engines.py
"""

from decimal import Decimal

import numpy as np
import pandas as pd
from nautilus_trader.backtest.engine import BacktestEngine, BacktestEngineConfig
from nautilus_trader.config import LoggingConfig
from nautilus_trader.examples.strategies.ema_cross import EMACross, EMACrossConfig
from nautilus_trader.model.currencies import USD, USDT
from nautilus_trader.model.data import BarType
from nautilus_trader.model.enums import AccountType, AssetClass, OmsType
from nautilus_trader.model.identifiers import InstrumentId, Symbol, TraderId, Venue
from nautilus_trader.model.instruments import Cfd
from nautilus_trader.model.objects import Money, Price, Quantity
from nautilus_trader.persistence.wranglers import BarDataWrangler
from nautilus_trader.test_kit.providers import TestInstrumentProvider


def synthetic_bars(start_px: float, n: int, seed: int, vol: float) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    close = start_px * np.exp(np.cumsum(rng.normal(0.0, vol, n)))
    open_ = np.concatenate([[start_px], close[:-1]])
    wick = np.abs(rng.normal(0.0, vol / 2, n)) * close
    idx = pd.date_range("2024-01-01", periods=n, freq="1min", tz="UTC")
    return pd.DataFrame(
        {
            "open": open_,
            "high": np.maximum(open_, close) + wick,
            "low": np.minimum(open_, close) - wick,
            "close": close,
            "volume": rng.uniform(1.0, 10.0, n),
        },
        index=idx,
    )


def gold_cfd() -> Cfd:
    return Cfd(
        instrument_id=InstrumentId.from_str("XAUUSD.SIM"),
        raw_symbol=Symbol("XAU/USD"),
        asset_class=AssetClass.COMMODITY,
        quote_currency=USD,
        price_precision=2,
        price_increment=Price.from_str("0.01"),
        size_precision=0,
        size_increment=Quantity.from_int(1),
        lot_size=Quantity.from_int(1),
        margin_init=Decimal("0.05"),
        margin_maint=Decimal("0.05"),
        maker_fee=Decimal("0.0001"),
        taker_fee=Decimal("0.0001"),
        ts_event=0,
        ts_init=0,
    )


def run_engine(name, instrument, venue, base_ccy, balance, start_px, seed, trade_size) -> dict:
    engine = BacktestEngine(
        BacktestEngineConfig(
            trader_id=TraderId(f"{name}-001"),
            logging=LoggingConfig(log_level="ERROR"),
        )
    )
    engine.add_venue(
        venue=Venue(venue),
        oms_type=OmsType.NETTING,
        account_type=AccountType.MARGIN,
        base_currency=base_ccy,
        starting_balances=[balance],
    )
    engine.add_instrument(instrument)
    bar_type = BarType.from_str(f"{instrument.id}-1-MINUTE-LAST-EXTERNAL")
    bars = BarDataWrangler(bar_type, instrument).process(synthetic_bars(start_px, 5_000, seed, 0.001))
    engine.add_data(bars)
    engine.add_strategy(
        EMACross(
            EMACrossConfig(
                instrument_id=instrument.id,
                bar_type=bar_type,
                trade_size=Decimal(trade_size),
                fast_ema_period=10,
                slow_ema_period=20,
            )
        )
    )
    engine.run()
    fills = engine.trader.generate_order_fills_report()
    account = engine.trader.generate_account_report(Venue(venue))
    result = {
        "engine": name,
        "bars": len(bars),
        "fills": len(fills),
        "final_total": str(account["total"].iloc[-1]) if len(account) else None,
        "fills_digest": int(
            pd.util.hash_pandas_object(fills[["side", "filled_qty", "avg_px"]].astype(str), index=False).sum()
        )
        if len(fills)
        else 0,
    }
    engine.dispose()
    return result


def main() -> int:
    runs = []
    for _ in range(2):
        a = run_engine(
            "ENGINE_A_CRYPTO",
            TestInstrumentProvider.btcusdt_perp_binance(),
            "BINANCE",
            None,
            Money(100_000, USDT),
            60_000.0,
            1,
            "0.010",
        )
        b = run_engine("ENGINE_B_GOLD", gold_cfd(), "SIM", USD, Money(100_000, USD), 2_000.0, 2, "1")
        runs.append((a, b))
        print(a)
        print(b)
    assert runs[0] == runs[1], "non déterministe entre deux passages"
    assert runs[0][0]["fills"] > 0 and runs[0][1]["fills"] > 0, "aucun ordre exécuté"
    print("OK : deux moteurs isolés, résultats identiques sur deux passages")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
