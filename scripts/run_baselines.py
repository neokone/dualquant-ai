"""Phase 5: run baselines and pre-registered candidates, IS then OOS, 3 cost scenarios.

``--dataset synthetic`` (default): both engines on seeded random walks, software evidence only.
``--dataset mexc_btc_usdt_min5`` (or ``_min1``): Engine A on the verified MEXC snapshot with the
observed funding series; Engine B has no real data and is skipped. Real registries are
append-only and never deleted: re-running identical trials charges nothing new.
Usage: poetry run python -I scripts/run_baselines.py [--dataset NAME] [--bars 10000]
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
from dualquant.research.datasets import REAL_DATASETS, load_real_dataset  # noqa: E402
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


def _inputs(
    args: argparse.Namespace, seeds: SeedRegistry
) -> list[tuple[EngineId, str, pd.DataFrame, pd.Timedelta, tuple[Any, ...]]]:
    if args.dataset != "synthetic":
        ds = load_real_dataset(args.dataset, ROOT)
        return [(ds.engine_id, ds.spec_file, ds.bars, ds.freq, ds.funding)]
    out = []
    for engine, (spec_file, px) in SPECS.items():
        bars = random_walk_bars(
            seeds,
            f"phase5:{engine}",
            start="2024-01-01",
            periods=args.bars,
            freq="1min",
            start_price=px,
            vol_per_bar=0.001,
        )
        out.append((engine, spec_file, bars, pd.Timedelta(minutes=1), ()))
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", default="synthetic", choices=("synthetic", *REAL_DATASETS))
    parser.add_argument("--bars", type=int, default=10_000)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--registry", type=Path)
    args = parser.parse_args()
    tag = args.dataset.upper()
    out = args.out or ROOT / f"docs/research/PHASE5_BASELINES_{tag}.md"
    reg_path = args.registry or ROOT / f"research/experiments/phase5_{args.dataset}.jsonl"
    synthetic = args.dataset == "synthetic"

    cfg = load_config(ROOT / "config")
    seeds = SeedRegistry(cfg.global_.seed)
    if synthetic and reg_path.exists():
        reg_path.unlink()  # a synthetic rerun replaces its own evidence file only; real ones never
    registry = TrialRegistry(reg_path, load_hypotheses(ROOT / "research/hypotheses"))
    capital = {
        EngineId.ENGINE_A_CRYPTO: cfg.engine_a.virtual_capital_usd,
        EngineId.ENGINE_B_GOLD: cfg.engine_b.virtual_capital_usd,
    }
    limits = {EngineId.ENGINE_A_CRYPTO: cfg.risk_a, EngineId.ENGINE_B_GOLD: cfg.risk_b}
    rows = []
    recorded: set[str] = set()
    inputs = _inputs(args, seeds)
    for engine, spec_file, bars, freq, funding in inputs:
        spec = load_spec(ROOT / "config/instruments" / spec_file)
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
                        freq,
                        Decimal(capital[engine]),
                        scenario,
                        cfg.global_.seed,
                        100_000_000,
                        strategy_factory(name, engine, limits[engine]),
                        name,
                        funding=funding,
                    )
                    report = run_engine(run)
                    signal = entry.make_signal()
                    trial = registry.record(
                        entry.hypothesis_id,
                        name,
                        family=signal.family,
                        params=signal.params(),
                        split=split,
                        report=report,
                    )
                    recorded.add(trial.trial_id)
                    rows.append(_row(engine, name, split, scenario, report))
    # this execution only: the registry also keeps trials of earlier simulator versions
    trials = [t for t in registry.trials() if t.trial_id in recorded]
    evals = [
        evaluate_candidate(n, e.value, trials, BASELINES)
        for e, *_ in inputs
        for n in CATALOG
        if n not in BASELINES
    ]
    table = pd.DataFrame(rows)
    if synthetic:
        header = [
            "# Phase 5 — baselines et candidats sur données SYNTHÉTIQUES",
            "",
            "> Données synthétiques (marche aléatoire, seed de `config/global_config.yaml`) :",
            "> aucune affirmation de marché. Ce rapport prouve le fonctionnement de la chaîne",
            "> et des protections, pas une rentabilité.",
        ]
    else:
        ds = load_real_dataset(args.dataset, ROOT)
        header = [
            f"# Phase 5 — baselines et candidats sur données RÉELLES ({args.dataset})",
            "",
            "> Simulation historique sur données réelles MEXC (`docs/research/DATA_SOURCES.md`) : spec et frais",
            "> observés le 2026-10-16 appliqués rétroactivement, spread estimé à 1 tick, funding observé.",
            "> Un résultat passé simulé n'est pas une promesse de résultat futur.",
            "",
            f"Données : {ds.description} ; {len(ds.funding)} règlements de funding observés.",
        ]
    lines = [
        *header,
        "",
        f"Commande : `poetry run python -I scripts/run_baselines.py --dataset {args.dataset}` ;"
        " split chronologique 70 % IS / 30 % OOS ; paramètres pré-enregistrés"
        " (`src/dualquant/strategies/catalog.py`) ; capital et limites de risque de `config/`."
        f" Registre des essais : `{reg_path.relative_to(ROOT)}` (tête `{registry.head_digest()[:16]}`).",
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
    out.write_text("\n".join(lines), encoding="utf-8")
    print(f"{len(trials)} trials recorded, report written to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
