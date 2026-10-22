"""Write an Engine A instrument spec from a frozen MEXC contract detail and funding snapshot.

Every value comes from ``data/raw/mexc/<SYMBOL>_contract_detail_<date>.json`` (OBSERVED) or the
latest funding snapshot (constant carry = mean of the observed rates, ESTIMATED). Two research
choices are explicit and flagged in the spec:

- fees are floored at the standard public MEXC Futures fees (maker 0.01 %, taker 0.04 %): some
  contracts are temporarily at 0 % (promotion), which must not make history look cheaper;
- margin_init is 5 % (20x chosen leverage), as for BTC and ETH, never the venue maximum.

Usage: poetry run python -I scripts/spec_from_detail.py SYMBOL [SYMBOL ...]
"""

from __future__ import annotations

import json
import sys
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dualquant.data.snapshots import latest_snapshot, read_snapshot  # noqa: E402
from dualquant.instruments.specs import load_spec  # noqa: E402

RAW = ROOT / "data/raw/mexc"
FEE_FLOOR = {"maker": Decimal("0.0001"), "taker": Decimal("0.0004")}  # public base fees, 2026-10-22
MARGIN_INIT = Decimal("0.05")


def _dec(value: object) -> str:
    return format(Decimal(str(value)).normalize(), "f")


def write_spec(symbol: str) -> Path:
    detail_path = max(RAW.glob(f"{symbol}_contract_detail_*.json"))
    frozen = json.loads(detail_path.read_text(encoding="utf-8"))
    c = frozen["contract_detail"]
    if c["symbol"] != symbol or c["quoteCoin"] != "USDT" or c["settleCoin"] != "USDT":
        raise ValueError(f"{detail_path.name}: not a USDT-settled {symbol} contract")
    day = frozen["retrieved_at"][:10]
    funding = read_snapshot(latest_snapshot(RAW, f"{symbol}_funding_"))
    rates = [Decimal(str(r)) for r in funding["funding_rate"]]
    carry = (sum(rates) / len(rates)).quantize(Decimal("0.000001"))
    maker, taker = Decimal(str(c["makerFeeRate"])), Decimal(str(c["takerFeeRate"]))
    floored = maker < FEE_FLOOR["maker"] or taker < FEE_FLOOR["taker"]
    maker, taker = max(maker, FEE_FLOOR["maker"]), max(taker, FEE_FLOOR["taker"])
    fee_prov = "ASSUMPTION" if floored else "OBSERVED"
    spread = frozen["top_of_book_spread_ticks"]
    asset = symbol.removesuffix("_USDT").lower()
    rel = detail_path.relative_to(ROOT)
    fee_note = (
        f" Frais observés maker {_dec(c['makerFeeRate'])} / taker {_dec(c['takerFeeRate'])} (promotion) :"
        " relevés au plancher des frais publics de base 0,01 % / 0,04 % pour ne pas embellir l'historique."
        if floored
        else " Maker et taker sont les frais publics de base, pas ceux d'un compte particulier."
    )
    text = f"""# Moteur A. Généré par scripts/spec_from_detail.py depuis {rel}
# (API publique MEXC Futures contract/detail, {day}). Valeurs appliquées aux données antérieures :
# le runner le signale (SPEC_APPLIED_RETROACTIVELY).
spec_version: "1.0.0-observed"
effective_date: {day}
source: "OBSERVED: MEXC contract/detail {symbol}, {day} ({rel})"
engine_id: ENGINE_A_CRYPTO
kind: CRYPTO_PERPETUAL
venue: MEXC
symbol: {symbol}
base_currency: {c["baseCoin"]}
quote_currency: USDT
settlement_currency: USDT
quantity_unit: contract
tick_size: "{_dec(c["priceUnit"])}"
contract_size: "{_dec(c["contractSize"])}"
quantity_step: "{_dec(c["volUnit"])}"
min_quantity: "{_dec(c["minVol"])}"
max_quantity: "{_dec(c["maxVol"])}"
maker_fee: "{_dec(maker)}"
taker_fee: "{_dec(taker)}"
margin_init: "{_dec(MARGIN_INIT)}"
margin_maint: "{_dec(c["maintenanceMarginRate"])}"
carry_interval_hours: 8
carry_anchor_hour_utc: 0
carry_rate_long: "{_dec(carry)}"
carry_rate_short: "{_dec(-carry)}"
typical_spread_ticks: "{_dec(max(Decimal(1), Decimal(str(spread["median"]))))}"
provenance:
  tick_size: OBSERVED
  contract_size: OBSERVED
  quantity_step: OBSERVED
  min_quantity: OBSERVED
  max_quantity: OBSERVED
  maker_fee: {fee_prov}
  taker_fee: {fee_prov}
  margin_init: ASSUMPTION
  margin_maint: OBSERVED
  carry_interval_hours: OBSERVED
  carry_rate_long: ESTIMATED
  carry_rate_short: ESTIMATED
  typical_spread_ticks: ESTIMATED
notes: >-
  margin_init 5 % = levier choisi 20x (levier max observé {c["maxLeverage"]}x) ; margin_maint observée au
  premier palier de risque. Funding constant = moyenne des {len(rates)} taux observés
  ({funding.index[0]:%Y-%m-%d} → {funding.index[-1]:%Y-%m-%d}) ; les runs sur données réelles utilisent la
  série observée elle-même. Spread : {spread["samples"]} échantillons du carnet le {day} (médiane
  {_dec(spread["median"])} tick, max {spread["max"]}), pas un historique.{fee_note}
"""
    out = ROOT / f"config/instruments/engine_a_mexc_{asset}_usdt_perp.yaml"
    out.write_text(text, encoding="utf-8")
    load_spec(out)  # validates every field
    return out


def main() -> int:
    for symbol in sys.argv[1:]:
        print(write_spec(symbol).relative_to(ROOT))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
