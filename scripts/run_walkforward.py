"""Phase 6: regimes, walk-forward selection with bounded adaptation, and ablation, per engine.

``--dataset synthetic`` (default): regime-switching random walks with known truth, software
evidence only. ``--dataset mexc_btc_usdt_min5``: Engine A on the verified MEXC snapshot with
observed funding; real registries are append-only and never deleted.
Usage: poetry run python -I scripts/run_walkforward.py [--dataset NAME]
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import dualquant  # noqa: E402
from dualquant.common.deterministic import SeedRegistry  # noqa: E402
from dualquant.common.events import EngineId  # noqa: E402
from dualquant.config.loader import load_config  # noqa: E402
from dualquant.config.models import RiskLimits  # noqa: E402
from dualquant.data.synthetic import RegimeSegment, regime_switching_bars  # noqa: E402
from dualquant.engines.runner import EngineRunReport, EngineRunSpec, run_engine  # noqa: E402
from dualquant.instruments.specs import InstrumentSpec, load_spec  # noqa: E402
from dualquant.regimes.diagnostics import diagnose  # noqa: E402
from dualquant.regimes.hmm import (  # noqa: E402
    GaussianHMMParams,
    HMMRegimeClassifier,
    fit_gaussian_hmm,
    log_returns,
)
from dualquant.regimes.rules import TREND_STATES, RuleRegimeClassifier  # noqa: E402
from dualquant.research.ablation import ablate  # noqa: E402
from dualquant.research.adaptation import AdaptationPolicy, select_per_fold  # noqa: E402
from dualquant.research.datasets import REAL_DATASETS, load_real_dataset  # noqa: E402
from dualquant.research.guards import require_guards_intact  # noqa: E402
from dualquant.research.registry import Split, TrialRegistry, load_hypotheses  # noqa: E402
from dualquant.research.search import SearchSpace, param_key  # noqa: E402
from dualquant.research.walkforward import Fold, WalkForwardPlan, walk_forward_plan  # noqa: E402
from dualquant.simulation.costs import CostScenario  # noqa: E402
from dualquant.strategies.catalog import BASELINES, signal_strategy_factory  # noqa: E402
from dualquant.strategies.signals import (  # noqa: E402
    BarView,
    BuyAndHold,
    FlatBaseline,
    RegimeGated,
    SignalModel,
    TrendMomentum,
)

FREQ = pd.Timedelta(minutes=1)
SELECTION_SCENARIO = CostScenario.DEGRADED
OOS_SCENARIOS = (CostScenario.DEGRADED, CostScenario.STRESS)
WARMUP_BARS = 600  # causal warm-up taken from data *before* each test window; never traded
REFERENCE = {"fast": 10, "slow": 30}
SPACE = SearchSpace(
    name="trend_ema_wf",
    version=1,
    hypothesis_id="H-WF_TREND_EMA",
    grid={"fast": (5, 10, 20), "slow": (30, 60, 120)},
)
POLICY = AdaptationPolicy(hysteresis=0.2, cooldown_folds=1, max_changes=2)  # 0.2 USD = 1 % of 20
ENGINES = {
    EngineId.ENGINE_A_CRYPTO: ("engine_a_mexc_btc_usdt_perp.yaml", 60_000.0),
    EngineId.ENGINE_B_GOLD: ("engine_b_xauusd_cfd.yaml", 2_000.0),
}
SEGMENTS = (
    RegimeSegment("LOW_VOL", 2500, 0.0006, 0.00004),
    RegimeSegment("HIGH_VOL", 1500, 0.0018, 0.0),
    RegimeSegment("LOW_VOL", 2500, 0.0006, -0.00004),
    RegimeSegment("HIGH_VOL", 1500, 0.0018, 0.00008),
    RegimeSegment("LOW_VOL", 2500, 0.0006, 0.0),
    RegimeSegment("HIGH_VOL", 1500, 0.0018, -0.00008),
    RegimeSegment("LOW_VOL", 3000, 0.0006, 0.00004),
)


@dataclass(frozen=True, slots=True)
class Ctx:
    engine: EngineId
    spec: InstrumentSpec
    bars: pd.DataFrame
    capital: Decimal
    limits: RiskLimits
    seed: int
    registry: TrialRegistry
    freq: pd.Timedelta
    funding: tuple[tuple[int, Decimal], ...]
    dataset: str
    recorded: set[str]  # trial ids of this execution: reports never mix simulator versions


def _run(
    ctx: Ctx,
    part: pd.DataFrame,
    make: Callable[[], SignalModel],
    label: str,
    scenario: CostScenario,
    start_ns: int,
) -> EngineRunReport:
    frame = part.copy()
    frame.attrs.update(ctx.bars.attrs)
    factory = signal_strategy_factory(make, ctx.engine, ctx.limits, trade_start_ns=start_ns)
    run = EngineRunSpec(
        ctx.engine,
        ctx.spec,
        frame,
        ctx.freq,
        ctx.capital,
        scenario,
        ctx.seed,
        100_000_000,
        factory,
        label,
        funding=ctx.funding,
    )
    return run_engine(run)


def _test_window(ctx: Ctx, fold: Fold) -> tuple[pd.DataFrame, int]:
    start = max(0, fold.test.start - WARMUP_BARS)
    first_decision = ctx.bars.index[fold.test.start] + ctx.freq  # close of the first test bar
    return ctx.bars.iloc[start : fold.test.stop], int(first_decision.value)


def _trend(p: dict[str, Any]) -> Callable[[], SignalModel]:
    return lambda: TrendMomentum(int(p["fast"]), int(p["slow"]))


def _oos(
    ctx: Ctx,
    fold: Fold,
    hyp: str,
    name: str,
    make: Callable[[], SignalModel],
    params: dict[str, Any],
    plan: str | None,
) -> list[dict[str, Any]]:
    part, start_ns = _test_window(ctx, fold)
    rows = []
    for scenario in OOS_SCENARIOS:
        rep = _run(ctx, part, make, f"{name}:{param_key(params)}", scenario, start_ns)
        signal = make()
        trial = ctx.registry.record(
            hyp,
            name,
            family=signal.family,
            params=params,
            split=Split.OUT_OF_SAMPLE,
            report=rep,
            plan_digest=plan,
            fold=fold.index,
        )
        ctx.recorded.add(trial.trial_id)
        rows.append(_row(ctx.engine, fold.index, name, scenario, rep))
    return rows


def _row(
    engine: EngineId, fold: int, name: str, scenario: CostScenario, rep: EngineRunReport
) -> dict[str, Any]:
    m = rep.metrics
    return {
        "engine": engine.value,
        "fold": fold,
        "strategy": name,
        "scenario": scenario.value,
        "trades": m.trades if m else 0,
        "net_pnl": round(float(rep.net_pnl), 6),
        "commissions": round(float(rep.commissions), 6),
        "carry": round(float(rep.carry), 6),
        "max_dd": round(m.max_drawdown, 4) if m else None,
    }


def _hmm_params(ctx: Ctx, fold: Fold) -> GaussianHMMParams:
    return fit_gaussian_hmm(log_returns(ctx.bars["close"].iloc[fold.train].to_numpy()))


def _diagnostics(ctx: Ctx, plan: WalkForwardPlan, truth: pd.Series | None) -> list[dict[str, Any]]:
    out = []
    for fold in plan.folds:
        part, _ = _test_window(ctx, fold)
        offset = fold.test.start - max(0, fold.test.start - WARMUP_BARS)
        classifiers: dict[str, tuple[Any, Callable[[str], str]]] = {
            "rule_regime (axe vol)": (RuleRegimeClassifier(), lambda s: s.split("_", 1)[1]),
            "hmm_regime": (HMMRegimeClassifier(_hmm_params(ctx, fold)), lambda s: s.removeprefix("HMM_")),
        }
        for name, (clf, to_truth) in classifiers.items():
            preds = [clf.update(BarView(r.open, r.high, r.low, r.close)) for r in part.itertuples()]
            mapped = [None if p is None else to_truth(p) for p in preds[offset:]]
            d = diagnose(mapped, None if truth is None else list(truth.iloc[fold.test]))
            out.append(
                {
                    "engine": ctx.engine.value,
                    "fold": fold.index,
                    "classifier": name,
                    "agreement": round(d.agreement, 3) if d.agreement is not None else None,
                    "switches": d.switches,
                    "true_changes": d.true_changes,
                    "detected": d.detected_changes,
                    "mean_delay_bars": "N/A (no change)"
                    if d.mean_detection_delay_bars is None
                    else d.mean_detection_delay_bars,
                    "false_switches": d.false_switches,
                }
            )
    return out


def _engine(ctx: Ctx, plan: WalkForwardPlan) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    combos = SPACE.combinations(lambda c: int(c["fast"]) < int(c["slow"]))
    if param_key(REFERENCE) not in {param_key(c) for c in combos}:
        raise SystemExit("reference parameters must belong to the search space")
    n_folds = len(plan.folds)
    wf_plan = f"{SPACE.digest()}:{plan.digest()}:{ctx.engine.value}:{ctx.dataset}:results{dualquant.RESULTS_VERSION}"
    ctx.registry.reserve(
        SPACE.hypothesis_id,
        wf_plan,
        len(combos) * n_folds + 2 * len(OOS_SCENARIOS) * n_folds,
        f"walk-forward {SPACE.name} v{SPACE.version} on {ctx.engine.value}: train grid + selected OOS + reference OOS",
    )
    rows: list[dict[str, Any]] = []
    train_scores: list[dict[str, float]] = []
    for fold in plan.folds:
        part = ctx.bars.iloc[fold.train]
        scores = {}
        for combo in combos:
            rep = _run(ctx, part, _trend(combo), f"{SPACE.name}:{param_key(combo)}", SELECTION_SCENARIO, 0)
            trial = ctx.registry.record(
                SPACE.hypothesis_id,
                SPACE.name,
                family="TREND_MOMENTUM",
                params=combo,
                split=Split.IN_SAMPLE,
                report=rep,
                plan_digest=wf_plan,
                fold=fold.index,
            )
            ctx.recorded.add(trial.trial_id)
            scores[param_key(combo)] = float(rep.net_pnl)
        train_scores.append(scores)
    selections = select_per_fold(train_scores, param_key(REFERENCE), POLICY)
    for fold, sel in zip(plan.folds, selections, strict=True):
        chosen = dict(zip(("fast", "slow"), _parse(sel.chosen), strict=True))
        rows += _oos(ctx, fold, SPACE.hypothesis_id, "trend_ema_wf", _trend(chosen), chosen, wf_plan)
        rows += _oos(ctx, fold, SPACE.hypothesis_id, "trend_ema", _trend(REFERENCE), REFERENCE, wf_plan)
        rows += _oos(ctx, fold, "H-BASELINES", "flat", FlatBaseline, {}, None)
        rows += _oos(ctx, fold, "H-BASELINES", "buy_and_hold", BuyAndHold, {}, None)
        rows += _oos(
            ctx,
            fold,
            "H-REGIME_GATE_RULES",
            "trend_ema+rule_regime",
            lambda: RegimeGated(_trend(REFERENCE)(), RuleRegimeClassifier(), TREND_STATES),
            dict(REFERENCE),
            None,
        )
        hmm = _hmm_params(ctx, fold)  # estimated on this fold's training window only
        rows += _oos(
            ctx,
            fold,
            "H-REGIME_GATE_HMM",
            "trend_ema+hmm_regime",
            lambda hmm=hmm: RegimeGated(
                _trend(REFERENCE)(), HMMRegimeClassifier(hmm), frozenset({"HMM_LOW_VOL"})
            ),
            {**REFERENCE, "hmm_params": hmm.digest()},
            None,
        )
    sel_rows = [
        {
            "engine": ctx.engine.value,
            "fold": s.fold,
            "chosen": s.chosen,
            "best_in_train": s.best_in_train,
            "changed": s.changed,
            "reason": s.reason,
        }
        for s in selections
    ]
    return rows, sel_rows


def _parse(key: str) -> tuple[int, int]:
    p = json.loads(key)
    return int(p["fast"]), int(p["slow"])


def make_plan(n: int, freq: pd.Timedelta, synthetic: bool) -> WalkForwardPlan:
    """Pre-declared plans: synthetic as in the first Phase 6 run; real data purge one day."""
    if synthetic:
        return walk_forward_plan(
            n, n_folds=4, min_train=4000, purge=200, holdout_fraction=0.15, anchored=True
        )
    day = int(pd.Timedelta(days=1) / freq)
    return walk_forward_plan(
        n, n_folds=4, min_train=int(n * 0.3), purge=day, holdout_fraction=0.15, anchored=True
    )


def _inputs(
    dataset: str, seeds: SeedRegistry
) -> list[tuple[EngineId, str, pd.DataFrame, pd.Series | None, pd.Timedelta, tuple[Any, ...]]]:
    if dataset != "synthetic":
        ds = load_real_dataset(dataset, ROOT)
        return [(ds.engine_id, ds.spec_file, ds.bars, None, ds.freq, ds.funding)]
    out = []
    for engine, (spec_file, px) in ENGINES.items():
        bars, truth = regime_switching_bars(
            seeds, f"phase6:{engine}", start="2024-01-01", segments=SEGMENTS, freq="1min", start_price=px
        )
        out.append((engine, spec_file, bars, truth, FREQ, ()))
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", default="synthetic", choices=("synthetic", *REAL_DATASETS))
    parser.add_argument("--out", type=Path)
    parser.add_argument("--registry", type=Path)
    args = parser.parse_args()
    synthetic = args.dataset == "synthetic"
    out_path = args.out or ROOT / f"docs/research/PHASE6_WALKFORWARD_{args.dataset.upper()}.md"
    reg_path = args.registry or ROOT / f"research/experiments/phase6_{args.dataset}.jsonl"

    require_guards_intact(ROOT)  # research may not run on altered risk guards or acceptance code
    cfg = load_config(ROOT / "config")
    limits_before = {
        e: lim.fingerprint()
        for e, lim in ((EngineId.ENGINE_A_CRYPTO, cfg.risk_a), (EngineId.ENGINE_B_GOLD, cfg.risk_b))
    }
    seeds = SeedRegistry(cfg.global_.seed)
    if synthetic:
        for path in (reg_path, reg_path.with_suffix(".plans.jsonl")):
            if path.exists():
                path.unlink()  # a synthetic rerun replaces its own evidence files only; real ones never
    registry = TrialRegistry(reg_path, load_hypotheses(ROOT / "research/hypotheses"))
    capital = {
        EngineId.ENGINE_A_CRYPTO: cfg.engine_a.virtual_capital_usd,
        EngineId.ENGINE_B_GOLD: cfg.engine_b.virtual_capital_usd,
    }
    limits = {EngineId.ENGINE_A_CRYPTO: cfg.risk_a, EngineId.ENGINE_B_GOLD: cfg.risk_b}
    inputs = _inputs(args.dataset, seeds)
    engines = [e for e, *_ in inputs]
    n, freq = len(inputs[0][2]), inputs[0][4]
    plan = make_plan(n, freq, synthetic)
    rows, selections, diags = [], [], []
    recorded: set[str] = set()
    for engine, spec_file, bars, truth, freq, funding in inputs:
        ctx = Ctx(
            engine,
            load_spec(ROOT / "config/instruments" / spec_file),
            bars,
            Decimal(capital[engine]),
            limits[engine],
            cfg.global_.seed,
            registry,
            freq,
            funding,
            args.dataset,
            recorded,
        )
        r, s = _engine(ctx, plan)
        rows += r
        selections += s
        diags += _diagnostics(ctx, plan, truth)
    after = load_config(ROOT / "config")
    if {
        EngineId.ENGINE_A_CRYPTO: after.risk_a.fingerprint(),
        EngineId.ENGINE_B_GOLD: after.risk_b.fingerprint(),
    } != limits_before:
        raise SystemExit("risk limits changed during research: results discarded")
    require_guards_intact(ROOT)
    trials = [t for t in registry.trials() if t.trial_id in recorded]
    ablations = [
        ablate(comp, "trend_ema", e.value, trials, BASELINES)
        for e in engines
        for comp in ("trend_ema_wf", "trend_ema+rule_regime", "trend_ema+hmm_regime")
    ]
    folds_tbl = pd.DataFrame(
        [
            {
                "fold": f.index,
                "train": f"[{f.train.start}, {f.train.stop})",
                "test": f"[{f.test.start}, {f.test.stop})",
            }
            for f in plan.folds
        ]
    )
    comp_rows = [
        {
            "engine": a.engine_id,
            "component": a.component,
            "scenario": c.scenario,
            "component_net": round(c.component_net, 6),
            "reference_net": round(c.reference_net, 6),
            "best_baseline": f"{c.best_baseline} {c.best_baseline_net:.6f}",
            "folds_won": f"{c.folds_won}/{c.folds}",
            "trades": c.trades,
        }
        for a in ablations
        for c in a.comparisons
    ]
    if synthetic:
        header = [
            "# Phase 6 — régimes, walk-forward et ablation sur données SYNTHÉTIQUES",
            "",
            "> Données synthétiques (marche aléatoire à régimes connus, seed de `config/global_config.yaml`) :",
            "> aucune affirmation de marché. Ce rapport prouve la chaîne de sélection causale, la",
            "> discipline d'essais et la porte d'ablation, pas une rentabilité. Tous les composants",
            "> restent désactivés.",
        ]
        diag_title = "## Diagnostics de régime (fenêtres de test, vérité synthétique connue)"
        diag_text = [
            "La règle compare la volatilité à ses quantiles passés sur 500 barres : elle mesure une volatilité",
            "*relative* et s'accorde donc moins avec une vérité absolue que le HMM estimé sur l'entraînement.",
            "Le générateur synthétique est lui-même gaussien à deux variances : il correspond exactement au",
            "modèle HMM, ce qui le favorise. Ce n'est pas une preuve sur des marchés réels.",
        ]
    else:
        ds = load_real_dataset(args.dataset, ROOT)
        header = [
            f"# Phase 6 — régimes, walk-forward et ablation sur données RÉELLES ({args.dataset})",
            "",
            "> Simulation historique sur données réelles MEXC (`docs/research/DATA_SOURCES.md`) : spec et frais",
            "> observés le 2026-10-16 appliqués rétroactivement, spread estimé à 1 tick, funding observé.",
            "> Un résultat passé simulé n'est pas une promesse de résultat futur.",
            "",
            f"Données : {ds.description}.",
        ]
        diag_title = "## Diagnostics de régime (fenêtres de test, aucune vérité connue sur données réelles)"
        diag_text = ["Sans vérité de référence, seule la stabilité (changements, durée) est mesurable."]
    lines = [
        *header,
        "",
        f"Commande : `poetry run python -I scripts/run_walkforward.py --dataset {args.dataset}`. Registre :"
        f" `{reg_path.relative_to(ROOT)}` (tête `{registry.head_digest()[:16]}`)",
        f"(+ `.plans.jsonl`, réservation avant exécution). Essais enregistrés : {len(trials)}.",
        "",
        "## Protocole",
        "",
        f"- {n} barres de {freq} par moteur ; walk-forward ancré, 4 plis, purge {plan.purge} barres ;",
        f"  holdout final verrouillé `[{plan.holdout.start}, {plan.holdout.stop})`, jamais utilisé ici (plan `{plan.digest()}`).",
        f"- Chaque fenêtre de test reçoit {WARMUP_BARS} barres antérieures de préchauffage causal, sans ordre.",
        f"- Espace de recherche `{SPACE.name}` v{SPACE.version} (`{SPACE.digest()}`) : {SPACE.grid} ; sélection sur le net",
        f"  d'entraînement sous {SELECTION_SCENARIO.value}, test sous {', '.join(s.value for s in OOS_SCENARIOS)}.",
        f"- Adaptation bornée : hystérésis {POLICY.hysteresis} USD, refroidissement {POLICY.cooldown_folds} pli,"
        f" au plus {POLICY.max_changes} changements ; référence fixe {REFERENCE}.",
        "- HMM : 2 états gaussiens estimés sur le pli d'entraînement seul, filtrage causal en test.",
        "- Limites de risque et fichiers gardés vérifiés avant et après le run (empreintes inchangées).",
        "",
        folds_tbl.to_markdown(index=False),
        "",
        "## Décisions d'ablation",
        "",
        "| Moteur | Composant | Décision | Verdict | Raisons |",
        "|---|---|---|---|---|",
        *[
            f"| {a.engine_id} | {a.component} | {a.decision} | {a.verdict} | {'; '.join(a.reasons)} |"
            for a in ablations
        ],
        "",
        pd.DataFrame(comp_rows).to_markdown(index=False),
        "",
        *[
            f"> {e.value} : aucune transaction OOS, toutes stratégies confondues. Constat déjà établi en Phase 5 :"
            " avec 20 USD et les limites protégées, la taille minimale de l'instrument dépasse le budget de risque."
            for e in engines
            if not any(r["trades"] for r in rows if r["engine"] == e.value)
        ],
        "",
        "## Sélection walk-forward par pli",
        "",
        pd.DataFrame(selections).to_markdown(index=False),
        "",
        diag_title,
        "",
        *diag_text,
        "",
        pd.DataFrame(diags).to_markdown(index=False),
        "",
        "## Résultats OOS par pli",
        "",
        pd.DataFrame(rows).to_markdown(index=False),
        "",
    ]
    out_path.write_text("\n".join(lines), encoding="utf-8")
    print(f"{len(trials)} trials recorded, report written to {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
