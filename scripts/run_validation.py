"""Phase 7: statistical validation, overfitting controls, leakage probes and ledger checks.

Runs on Engine A only (Engine B cannot trade with 20 USD, see Phase 5). ``--dataset synthetic``
uses the Phase 6 regime series; a real data set (``--dataset mexc_btc_usdt_min5``) uses its Phase 6
selection region. Each is paired with a zero-drift random walk of matched volatility as a null
calibration. The final holdout of the Phase 6 plan stays locked: no component was enabled.
Usage: poetry run python -I scripts/run_validation.py [--dataset NAME] [--out REPORT.md]
"""

from __future__ import annotations

import argparse
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from run_walkforward import REFERENCE, SEGMENTS, SPACE, make_plan  # noqa: E402

from dualquant.common.deterministic import SeedRegistry  # noqa: E402
from dualquant.common.events import EngineId  # noqa: E402
from dualquant.config.loader import load_config  # noqa: E402
from dualquant.data.synthetic import random_walk_bars, regime_switching_bars  # noqa: E402
from dualquant.engines.runner import EngineRunReport, EngineRunSpec, run_engine  # noqa: E402
from dualquant.instruments.specs import load_spec  # noqa: E402
from dualquant.regimes.hmm import HMMRegimeClassifier, fit_gaussian_hmm, log_returns  # noqa: E402
from dualquant.regimes.rules import TREND_STATES, RuleRegimeClassifier  # noqa: E402
from dualquant.research.datasets import REAL_DATASETS, load_real_dataset  # noqa: E402
from dualquant.research.guards import require_guards_intact  # noqa: E402
from dualquant.research.registry import TrialRegistry, load_hypotheses  # noqa: E402
from dualquant.simulation.costs import CostScenario  # noqa: E402
from dualquant.statistics.bootstrap import bootstrap_ci  # noqa: E402
from dualquant.statistics.leakage import probe_causality  # noqa: E402
from dualquant.statistics.overfitting import (  # noqa: E402
    deflated_sharpe,
    neighbor_stability,
    pbo_cscv,
    probabilistic_sharpe,
    sharpe_per_period,
)
from dualquant.strategies.catalog import CATALOG, signal_strategy_factory  # noqa: E402
from dualquant.strategies.signals import BarView, RegimeGated, TrendMomentum  # noqa: E402

ENGINE = EngineId.ENGINE_A_CRYPTO
FREQ = pd.Timedelta(minutes=1)
DSR_PROMOTION = 0.95  # promotion rule: ablation ENABLED and DSR >= 0.95 before the holdout opens
LEAK_PROBE_BARS = 20_000  # causality is a property of the code; a bounded slice keeps probes fast
TREND_HYPOTHESES = ("H-TREND_EMA", "H-WF_TREND_EMA")


class _PeekNext:
    """Positive control: reads the next close of the frame it is given."""

    def __init__(self, closes: np.ndarray) -> None:
        self.closes, self.t = closes, 0

    def update(self, bar: BarView) -> int | None:
        t, self.t = self.t, self.t + 1
        return None if t + 1 >= len(self.closes) else int(np.sign(self.closes[t + 1] - bar.close))


class _FullSampleMean:
    """Positive control: compares each close with the mean of the whole series."""

    def __init__(self, closes: np.ndarray) -> None:
        self.mean = float(closes.mean())

    def update(self, bar: BarView) -> int | None:
        return 1 if bar.close > self.mean else -1


def _returns(rep: EngineRunReport) -> pd.Series:
    ts = [t for t, _ in rep.equity_curve]
    eq = np.array([v for _, v in rep.equity_curve])
    return pd.Series(np.diff(eq) / eq[:-1], index=ts[1:])


def _validate_dataset(
    name: str,
    bars: pd.DataFrame,
    cfg: Any,
    n_trials_charged: int,
    freq: pd.Timedelta = FREQ,
    funding: tuple[tuple[int, Decimal], ...] = (),
) -> dict[str, Any]:
    spec = load_spec(ROOT / "config/instruments/engine_a_mexc_btc_usdt_perp.yaml")
    capital = Decimal(cfg.engine_a.virtual_capital_usd)

    def run(fast: int, slow: int, scenario: CostScenario) -> EngineRunReport:
        factory = signal_strategy_factory(lambda: TrendMomentum(fast, slow), ENGINE, cfg.risk_a)
        label = f"trend_ema:{fast}/{slow}"
        return run_engine(
            EngineRunSpec(
                ENGINE,
                spec,
                bars,
                freq,
                capital,
                scenario,
                cfg.global_.seed,
                100_000_000,
                factory,
                label,
                funding=funding,
            )
        )

    combos = SPACE.combinations(lambda c: int(c["fast"]) < int(c["slow"]))
    reports = {
        (int(c["fast"]), int(c["slow"])): run(int(c["fast"]), int(c["slow"]), CostScenario.DEGRADED)
        for c in combos
    }
    series = {k: _returns(r) for k, r in reports.items()}
    matrix = pd.DataFrame(series).dropna()
    if len(matrix) < 0.99 * min(len(s) for s in series.values()):
        raise SystemExit("equity curves are not aligned across configurations")
    srs = {k: sharpe_per_period(matrix[k].to_numpy()) for k in series}
    best = max(sorted(srs), key=lambda k: srs[k])
    best_ret = matrix[best].to_numpy()
    rng = SeedRegistry(cfg.global_.seed).generator(f"phase7:bootstrap:{name}")
    pbo = pbo_cscv(matrix.to_numpy(), n_splits=10)
    dsr_grid = deflated_sharpe(best_ret, list(srs.values()))
    dsr_all = deflated_sharpe(best_ret, list(srs.values()), n_trials=max(len(srs), n_trials_charged))
    ci_mean = bootstrap_ci(best_ret, np.mean, rng, n_boot=1000)
    ci_sr = bootstrap_ci(best_ret, sharpe_per_period, rng, n_boot=1000)
    axes = [SPACE.grid["fast"], SPACE.grid["slow"]]
    stab = neighbor_stability({k: float(r.net_pnl) for k, r in reports.items()}, best, axes)
    costs = {s.value: float(run(*best, s).net_pnl) for s in CostScenario}
    ref = (int(REFERENCE["fast"]), int(REFERENCE["slow"]))
    return {
        "name": name,
        "bars": len(bars),
        "configs": len(reports),
        "best": best,
        "best_net": float(reports[best].net_pnl),
        "best_trades": m.trades if (m := reports[best].metrics) else 0,
        "reference_net": float(reports[ref].net_pnl),
        "sr": srs[best],
        "psr0": probabilistic_sharpe(best_ret),
        "dsr_grid": dsr_grid,
        "dsr_all": dsr_all,
        "pbo": pbo,
        "ci_mean": ci_mean,
        "ci_sr": ci_sr,
        "stability": stab,
        "costs": costs,
        "runs": len(reports) + len(costs),
        "ledger_max_gap": max(abs(float(r.ledger_gap)) for r in reports.values()),
        "active_bars": int(np.count_nonzero(best_ret)),
        "n_returns": len(best_ret),
        "halts": sorted(k for k, v in reports[best].decisions.items() if k.startswith("REFUSED") and v),
    }


def _leakage(bars: pd.DataFrame) -> tuple[list[dict[str, Any]], bool]:
    cuts = [len(bars) // 4, len(bars) // 2, 3 * len(bars) // 4]
    hmm = fit_gaussian_hmm(log_returns(bars["close"].to_numpy()[: cuts[0]]))
    models: dict[str, Any] = {name: (lambda _f, e=entry: e.make_signal()) for name, entry in CATALOG.items()}
    models["rule_regime"] = lambda _f: RuleRegimeClassifier()
    models["hmm_regime (paramètres estimés avant la 1re coupe)"] = lambda _f: HMMRegimeClassifier(hmm)
    models["trend_ema+rule_regime"] = lambda _f: RegimeGated(
        TrendMomentum(10, 30), RuleRegimeClassifier(), TREND_STATES
    )
    controls = {
        "CONTRÔLE POSITIF : lit la clôture suivante": lambda f: _PeekNext(f["close"].to_numpy()),
        "CONTRÔLE POSITIF : moyenne de toute la série": lambda f: _FullSampleMean(f["close"].to_numpy()),
    }
    rows, ok = [], True
    for name, make in {**models, **controls}.items():
        found = probe_causality(make, bars, cuts, seed=7)
        expected_leak = name in controls
        passed = bool(found) == expected_leak
        ok &= passed
        rows.append(
            {
                "modèle": name,
                "fuites détectées": len(found),
                "attendu": "fuite" if expected_leak else "aucune",
                "résultat": "OK" if passed else "ÉCHEC",
            }
        )
    return rows, ok


FIXED_IN_PHASE7 = [
    "## Échecs bloquants corrigés dans cette phase",
    "",
    "- Commissions, exposition et nombre de positions **sous-estimés** en mode NETTING. Nautilus",
    "  réutilise un identifiant de position, et seul le dernier cycle était compté. C'est corrigé",
    "  (instantanés de position inclus), avec un rapprochement ledger qui échoue en cas d'écart. Les",
    "  rapports des Phases 5 et 6 ont été régénérés. Le PnL net était déjà exact (lu sur le compte).",
    "",
]


def _pbo_cell(pbo: Any) -> str:
    """PBO over informative combinations, with the count excluded for lack of a ranking."""
    value = "non informatif" if pbo.pbo is None else f"{pbo.pbo:.3f}"
    return value if not pbo.n_degenerate else f"{value} ({pbo.n_degenerate} sans classement exclues)"


def _fmt(x: float | None, digits: int = 4) -> str:
    return "N/A" if x is None else f"{x:.{digits}g}"


def _selection(
    dataset: str, seeds: SeedRegistry
) -> tuple[pd.DataFrame, pd.Timedelta, tuple[tuple[int, Decimal], ...], str]:
    """Phase 6 selection region (everything before purge + locked holdout) of a data set."""
    if dataset == "synthetic":
        n = sum(s.periods for s in SEGMENTS)
        plan = make_plan(n, FREQ, synthetic=True)
        bars, _ = regime_switching_bars(
            seeds,
            f"phase6:{ENGINE}",
            start="2024-01-01",
            segments=SEGMENTS,
            freq="1min",
            start_price=60_000.0,
        )
        return bars.iloc[: plan.holdout.start - plan.purge], FREQ, (), "synthétique Phase 6"
    ds = load_real_dataset(dataset, ROOT)
    if ds.engine_id is not ENGINE:
        raise SystemExit(f"{dataset} is not an Engine A data set")
    plan = make_plan(len(ds.bars), ds.freq, synthetic=False)
    selection = ds.bars.iloc[: plan.holdout.start - plan.purge]  # the locked holdout is never read
    return selection, ds.freq, ds.funding, ds.description


def _matched_null(
    seeds: SeedRegistry, selection: pd.DataFrame, freq: pd.Timedelta, dataset: str
) -> pd.DataFrame:
    """Zero-drift random walk with the per-bar log-return volatility of the selection region."""
    if dataset == "synthetic":  # kept identical to the first Phase 7 run for reproducibility
        vol, component, price = 0.001, "phase7:null", 60_000.0
    else:
        vol = float(np.std(log_returns(selection["close"].to_numpy()), ddof=1))
        component, price = f"phase7:null:{dataset}", float(selection["close"].iloc[0])
    return random_walk_bars(
        seeds,
        component,
        start=f"{selection.index[0]:%Y-%m-%d %H:%M}",
        periods=len(selection),
        freq=f"{int(freq.total_seconds())}s",
        start_price=price,
        vol_per_bar=vol,
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", default="synthetic", choices=("synthetic", *REAL_DATASETS))
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    synthetic = args.dataset == "synthetic"
    out_path = args.out or ROOT / f"docs/research/PHASE7_VALIDATION_{args.dataset.upper()}.md"
    require_guards_intact(ROOT)
    cfg = load_config(ROOT / "config")
    seeds = SeedRegistry(cfg.global_.seed)
    hyps = load_hypotheses(ROOT / "research/hypotheses")
    integrity, charged = [], 0
    for path in sorted((ROOT / "research/experiments").glob(f"phase*_{args.dataset}.jsonl")):
        if path.name.endswith(".plans.jsonl"):
            continue
        reg = TrialRegistry(path, hyps)
        trials = reg.trials()  # verifies the hash chain; raises on any tampering
        reg.reservations()
        charged += sum(reg.charged(h) for h in TREND_HYPOTHESES)
        integrity.append(
            {
                "registre": path.name,
                "essais": len(trials),
                "chaîne": "intègre",
                "tête": reg.head_digest()[:16],
            }
        )

    selection, freq, funding, description = _selection(args.dataset, seeds)
    null = _matched_null(seeds, selection, freq, args.dataset)
    main_name = "régimes (Phase 6, hors holdout)" if synthetic else "réel (sélection Phase 6, hors holdout)"
    null_name = (
        "nul : marche aléatoire sans dérive" if synthetic else "nul : marche aléatoire, même volatilité"
    )
    results = [
        _validate_dataset(main_name, selection, cfg, charged, freq, funding),
        _validate_dataset(null_name, null, cfg, charged, freq),
    ]
    leak_rows, leak_ok = _leakage(selection if synthetic else selection.iloc[:LEAK_PROBE_BARS])
    if not leak_ok:
        raise SystemExit("leakage probe failed: a causal model leaked or a positive control was missed")
    require_guards_intact(ROOT)

    rows = []
    for r in results:
        pbo, dg, da = r["pbo"], r["dsr_grid"], r["dsr_all"]
        rows += [
            {"mesure": "barres / configurations", r["name"]: f"{r['bars']} / {r['configs']}"},
            {"mesure": "meilleure config (fast, slow) sur la période", r["name"]: str(r["best"])},
            {
                "mesure": "net meilleure config / référence 10-30 (USD, DEGRADED)",
                r["name"]: f"{r['best_net']:.4f} / {r['reference_net']:.4f}",
            },
            {"mesure": "transactions meilleure config", r["name"]: str(r["best_trades"])},
            {"mesure": "Sharpe par barre", r["name"]: _fmt(r["sr"])},
            {"mesure": "PSR (SR* = 0)", r["name"]: _fmt(r["psr0"], 3)},
            {
                "mesure": f"DSR (N = {dg.n_trials} configs de la grille)",
                r["name"]: f"{dg.dsr:.3f} (SR0 {dg.benchmark_sharpe:.4g})",
            },
            {
                "mesure": f"DSR (N = {da.n_trials} essais imputés aux hypothèses de tendance)",
                r["name"]: f"{da.dsr:.3f} (SR0 {da.benchmark_sharpe:.4g})",
            },
            {
                "mesure": f"PBO CSCV ({pbo.n_splits} blocs, {pbo.n_combinations} combinaisons)",
                r["name"]: _pbo_cell(pbo),
            },
            {"mesure": "P(perte OOS du meilleur IS)", r["name"]: f"{pbo.prob_oos_loss:.3f}"},
            {
                "mesure": "IC 95 % rendement moyen par barre",
                r["name"]: f"[{r['ci_mean'].low:.3g}, {r['ci_mean'].high:.3g}]",
            },
            {
                "mesure": "IC 95 % Sharpe par barre",
                r["name"]: f"[{r['ci_sr'].low:.3g}, {r['ci_sr'].high:.3g}]",
            },
            {
                "mesure": "voisins de grille : net min / moyen",
                r["name"]: f"{_fmt(r['stability'].neighbor_min)} / {_fmt(r['stability'].neighbor_mean)}",
            },
            {
                "mesure": "net meilleure config BASE / DEGRADED / STRESS",
                r["name"]: " / ".join(f"{v:.4f}" for v in r["costs"].values()),
            },
            {"mesure": "écart max ledger (USD)", r["name"]: f"{r['ledger_max_gap']:.1e}"},
            {
                "mesure": "barres à rendement non nul, meilleure config",
                r["name"]: f"{r['active_bars']} / {r['n_returns']}",
            },
            {"mesure": "refus du risque, meilleure config", r["name"]: ", ".join(r["halts"]) or "aucun"},
        ]
    table = pd.DataFrame(rows).groupby("mesure", sort=False).first().reset_index()
    command = "poetry run python -I scripts/run_validation.py" + (
        "" if synthetic else f" --dataset {args.dataset}"
    )
    if synthetic:
        header = [
            "# Phase 7 — validation statistique sur données SYNTHÉTIQUES",
            "",
            "> Données synthétiques : ces chiffres valident les outils (contrôle nul compris), pas une",
            "> stratégie. Le holdout final de la Phase 6 reste verrouillé : aucun composant n'a été activé.",
            "",
        ]
        reading = [
            "Lecture : sur le jeu nul, aucune configuration n'a d'avantage par construction. Une seule réalisation",
            "peut donner n'importe quel PBO ; sur 16 réalisations de bruit, le test unitaire vérifie une moyenne",
            "proche de 0,5. Sur les deux jeux, le DSR reste loin du seuil de 0,95 qui serait exigé, en plus de la",
            "porte d'ablation, avant d'ouvrir le holdout. Un net positif sur le jeu nul (meilleur de 9) illustre",
            "exactement le biais de sélection que le DSR corrige.",
        ]
        data_gap = [
            "- Aucune donnée de marché réelle. Les specs d'instruments sont `ASSUMPTION` ; la liquidation et",
            "  les sessions de l'or ne sont pas simulées.",
        ]
    else:
        real = results[0]
        passes = real["dsr_all"].dsr >= DSR_PROMOTION
        header = [
            f"# Phase 7 — validation statistique sur données RÉELLES ({args.dataset})",
            "",
            "> Simulation historique sur données réelles MEXC (`docs/research/DATA_SOURCES.md`) : spec et frais",
            "> observés le 2026-10-16 appliqués rétroactivement, spread estimé à 1 tick, funding observé.",
            "> Le holdout final du plan Phase 6 reste verrouillé : aucun composant n'a passé l'ablation.",
            "",
            f"Données : {description} ; région de sélection {len(selection)} barres",
            f"({selection.index[0]:%Y-%m-%d %H:%M} → {selection.index[-1]:%Y-%m-%d %H:%M} UTC).",
            "",
        ]
        reading = [
            f"Lecture : le meilleur des {real['configs']} réglages sur la période réelle fait"
            f" {real['best_net']:.4f} USD net (DEGRADED) ; son DSR, avec les {real['dsr_all'].n_trials} essais"
            f" imputés aux hypothèses de tendance sur ce jeu, vaut {real['dsr_all'].dsr:.3f}, donc"
            f" {'au-dessus' if passes else 'en dessous'} du seuil de {DSR_PROMOTION}. Le jeu nul a la même",
            "volatilité par barre que la période réelle mais aucune dérive : il montre ce que la sélection seule",
            "produit. Aucune ouverture du holdout n'est justifiée tant que la porte d'ablation Phase 6 rejette",
            "tous les composants.",
        ]
        data_gap = [
            "- Une seule source (MEXC), un seul instrument, environ un an de barres 5 min ; spread estimé",
            "  (pas d'historique de carnet), marge initiale `ASSUMPTION`, liquidation non simulée.",
            "- Les sondes de fuite tournent sur les 20 000 premières barres de la région de sélection.",
        ]
    first = results[0]
    activity = [
        f"Activité : la meilleure configuration n'a un rendement non nul que sur {first['active_bars']} des"
        f" {first['n_returns']} barres ({', '.join(first['halts']) or 'aucun refus du risque'}). La limite de",
        "pertes consécutives arrête toute nouvelle entrée pour le reste du run, sans remise à zéro automatique",
        "(`docs/architecture/RISK_MODEL.md`) : sur une longue période, ces statistiques décrivent surtout le",
        "début de la période. Les combinaisons CSCV sans classement (toutes les configurations à plat sur une",
        "moitié) sont exclues du PBO et comptées ; le PBO restant porte donc sur un sous-ensemble non",
        "aléatoire des combinaisons. Le walk-forward de la Phase 6, qui relance un run par pli, reste la",
        "mesure principale.",
    ]
    lines = [
        *header,
        f"Commande : `{command}`. Moteur A seulement (le moteur B ne",
        "peut pas trader avec 20 USD). Configurations : grille `trend_ema_wf` v1, coûts DEGRADED.",
        "",
        "## Sélection et surajustement",
        "",
        "Conventions : Sharpe **par barre** (non annualisé), rendements simples de l'équité ; DSR et PSR",
        "selon Bailey et López de Prado (2012, 2014), PBO selon Bailey, Borwein, López de Prado et Zhu",
        "(2017) ; IC par bootstrap stationnaire (Politis et Romano 1994, bloc moyen T^(1/3)). Le DSR avec N",
        "brut est conservateur, car les configurations sont corrélées. Le CSCV ignore la dépendance entre blocs.",
        "",
        table.to_markdown(index=False),
        "",
        *reading,
        "",
        *activity,
        "",
        "## Sondes de fuite temporelle (contrôles négatifs et positifs)",
        "",
        "Pour chaque coupe (1/4, 1/2, 3/4), le futur est réécrit deux fois : miroir en log-prix et chemin",
        "aléatoire. Une sortie qui change avant la coupe est une fuite.",
        "",
        pd.DataFrame(leak_rows).to_markdown(index=False),
        "",
        "## Ledger, positions et intégrité du registre",
        "",
        f"- {sum(r['runs'] for r in results)} runs : chaque run vérifie que le PnL net du compte égale la somme",
        "  des PnL réalisés de **tous** les cycles de position, plus le latent, moins le carry, et que les frais",
        "  des positions égalent ceux des fills (`SystemFailure` sinon).",
        "- Registres chaînés par hachage SHA-256 (modification, réordonnancement ou suppression interne",
        "  détectés). Une troncature de queue n'est détectable que contre la tête publiée ici :",
        "",
        pd.DataFrame(integrity).to_markdown(index=False),
        "",
        *(FIXED_IN_PHASE7 if synthetic else []),
        "## Lacunes déclarées (non masquées)",
        "",
        *data_gap,
        "- Le moteur B est non testable économiquement à 20 USD avec les limites protégées actuelles.",
        "- La CV purgée k-fold et la longueur de bloc optimale du bootstrap ne sont pas implémentées. Les",
        "  sondes de fuite sont empiriques et finies.",
        "- Aucune reprise après crash du moteur de simulation n'est testée au-delà de l'intégrité du registre",
        "  (relevant de la Phase 8 : paper/shadow, redémarrage, perte de connexion).",
        "",
    ]
    out_path.write_text("\n".join(lines), encoding="utf-8")
    print(f"validation report written to {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
