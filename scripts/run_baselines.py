"""Phase 5: run baselines and pre-registered candidates on both engines, IS then OOS, 3 cost scenarios.

DATA ARE SYNTHETIC until real market data adapters exist: results are software evidence only.
Usage: poetry run python -I scripts/run_baselines.py [--bars 10000] [--out REPORT.md]
"""

from __future__ import annotations

import argparse
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dualquant.common.deterministic import SeedRegistry  # noqa: E402
from dualquant.common.events import EngineId  # noqa: E402
from dualquant.config.loader import load_config  # noqa: E402
from dualquant.data.synthetic import random_walk_bars  # noqa: E402
from dualquant.engines.runner import EngineRunReport, EngineRunSpec, run_engine  # noqa: E402
from dualquant.instruments.specs import load_spec  # noqa: E402
from dualquant.research.registry import (  # noqa: E402
    Split,
    TrialRegistry,
    evaluate_candidate,
    load_hypotheses,
)
from dualquant.simulation.costs import CostScenario  # noqa: E402
from dualquant.strategies.catalog import BASELINES, CATALOG, strategy_factory  # noqa: E402

SPECS = {
    EngineId.ENGINE_A_CRYPTO: ("engine_a_mexc_btc_usdt_perp.yaml", 60_000.0),
    EngineId.ENGINE_B_GOLD: ("engine_b_xauusd_cfd.yaml", 2_000.0),
}


def _row(
    engine: EngineId, name: str, split: Split, scenario: CostScenario, report: EngineRunReport
) -> dict[str, Any]:
    m = report.metrics
    refusals = {k: v for k, v in report.decisions.items() if k.startswith("REFUSED")}
    rate = m.usd_per_calendar_second if m else None
    return {
        "engine": engine.value,
        "strategy": name,
        "split": split.value,
        "scenario": scenario.value,
        "trades": m.trades if m else 0,
        "net_pnl": float(report.net_pnl),
        "commissions": float(report.commissions),
        "spread_est": float(report.spread_cost_estimate),
        "carry": float(report.carry),
        "max_dd": round(m.max_drawdown, 4) if m else None,
        "usd_per_s": f"{rate:.2e}" if rate is not None else "N/A",
        "top_refusal": max(refusals, key=lambda k: refusals[k]) if refusals else "",
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--bars", type=int, default=10_000)
    parser.add_argument("--out", type=Path, default=ROOT / "docs/research/PHASE5_BASELINES_SYNTHETIC.md")
    parser.add_argument("--registry", type=Path, default=ROOT / "research/experiments/phase5_synthetic.jsonl")
    args = parser.parse_args()

    cfg = load_config(ROOT / "config")
    seeds = SeedRegistry(cfg.global_.seed)
    if args.registry.exists():
        args.registry.unlink()  # a synthetic rerun replaces its own evidence file only
    registry = TrialRegistry(args.registry, load_hypotheses(ROOT / "research/hypotheses"))
    capital = {
        EngineId.ENGINE_A_CRYPTO: cfg.engine_a.virtual_capital_usd,
        EngineId.ENGINE_B_GOLD: cfg.engine_b.virtual_capital_usd,
    }
    limits = {EngineId.ENGINE_A_CRYPTO: cfg.risk_a, EngineId.ENGINE_B_GOLD: cfg.risk_b}
    rows = []
    for engine, (spec_file, px) in SPECS.items():
        spec = load_spec(ROOT / "config/instruments" / spec_file)
        bars = random_walk_bars(
            seeds,
            f"phase5:{engine}",
            start="2024-01-01",
            periods=args.bars,
            freq="1min",
            start_price=px,
            vol_per_bar=0.001,
        )
        cut = int(len(bars) * 0.7)
        splits = {Split.IN_SAMPLE: bars.iloc[:cut], Split.OUT_OF_SAMPLE: bars.iloc[cut:]}
        for name, entry in CATALOG.items():
            for split, part in splits.items():
                frame = part.copy()
                frame.attrs.update(bars.attrs)
                for scenario in CostScenario:
                    run = EngineRunSpec(
                        engine,
                        spec,
                        frame,
                        pd.Timedelta(minutes=1),
                        Decimal(capital[engine]),
                        scenario,
                        cfg.global_.seed,
                        100_000_000,
                        strategy_factory(name, engine, limits[engine]),
                        name,
                    )
                    report = run_engine(run)
                    signal = entry.make_signal()
                    registry.record(
                        entry.hypothesis_id,
                        name,
                        family=signal.family,
                        params=signal.params(),
                        split=split,
                        report=report,
                    )
                    rows.append(_row(engine, name, split, scenario, report))
    trials = registry.trials()
    evals = [
        evaluate_candidate(n, e.value, trials, BASELINES)
        for e in SPECS
        for n in CATALOG
        if n not in BASELINES
    ]
    table = pd.DataFrame(rows)
    lines = [
        "# Phase 5 — baselines et candidats sur données SYNTHÉTIQUES",
        "",
        "> Données synthétiques (marche aléatoire, seed de `config/global_config.yaml`) :",
        "> aucune affirmation de marché. Ce rapport prouve le fonctionnement de la chaîne",
        "> et des protections, pas une rentabilité.",
        "",
        f"Commande : `poetry run python -I scripts/run_baselines.py --bars {args.bars}` ;"
        " split chronologique 70 % IS / 30 % OOS ; paramètres pré-enregistrés"
        " (`src/dualquant/strategies/catalog.py`) ; capital et limites de risque de `config/`."
        " Registre des essais : `research/experiments/phase5_synthetic.jsonl`.",
        "",
        "## Verdicts",
        "",
        "| Moteur | Candidat | Verdict | Raisons |",
        "|---|---|---|---|",
        *[f"| {v.engine_id} | {v.strategy} | {v.verdict} | {'; '.join(v.reasons)} |" for v in evals],
        "",
        "## Résultats par essai",
        "",
        table.to_markdown(index=False),
        "",
    ]
    args.out.write_text("\n".join(lines), encoding="utf-8")
    print(f"{len(trials)} trials recorded, report written to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
