"""Cross-asset replication of the four-week TSMOM rules (research/hypotheses/H-TSMOM_XASSET.yaml).

The two BTC rules run with their parameters unchanged on seven other liquid MEXC perpetuals,
with the protocol of ``scripts/run_rnd.py`` (monthly independent segments, research capital
1,000 USD per asset, adverse funding before observations, locked holdout). Pre-registered
decision, development region only:

- primary: the equal-weight portfolio of the seven assets (daily mean of the assets trading
  that day) must be net positive and beat the buy-and-hold portfolio under DEGRADED and
  STRESS, with DSR >= 0.95 on its DEGRADED daily returns;
- secondary: the rule must beat max(0, its best baseline) under STRESS on at least 4 assets.

The holdout opens only for a rule that passes both.

Usage: poetry run python -I scripts/run_tsmom_xasset.py
"""

from __future__ import annotations

import argparse
import importlib.util
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import dualquant  # noqa: E402
from dualquant.config.loader import load_config  # noqa: E402
from dualquant.instruments.specs import load_spec  # noqa: E402
from dualquant.research.datasets import load_real_dataset  # noqa: E402
from dualquant.research.guards import require_guards_intact  # noqa: E402
from dualquant.research.registry import Split, TrialRegistry, load_hypotheses  # noqa: E402
from dualquant.simulation.costs import CostScenario  # noqa: E402
from dualquant.statistics.overfitting import deflated_sharpe, sharpe_per_period  # noqa: E402
from dualquant.strategies.catalog import RND_BASELINES, XASSET_CATALOG  # noqa: E402

_spec = importlib.util.spec_from_file_location("run_rnd", ROOT / "scripts/run_rnd.py")
assert _spec is not None and _spec.loader is not None
rnd = importlib.util.module_from_spec(_spec)
sys.modules["run_rnd"] = rnd  # dataclasses resolve their module by name
_spec.loader.exec_module(rnd)

ASSETS = ("zec", "sol", "xrp", "near", "avax", "aave", "doge")
DATASETS = tuple(f"mexc_{a}_usdt_min60" for a in ASSETS)
RULES = ("xa_tsmom_4w_long", "xa_tsmom_4w_ls")
# 136 = 116 earlier trend trials + 20 hourly R&D configurations (docs/research/RND_HOURLY_MEXC.md)
PRIOR_TRIALS = 136
MIN_ASSETS = 4
CAPITAL = float(rnd.RESEARCH_CAPITAL)
STRESSED = (CostScenario.DEGRADED, CostScenario.STRESS)


def _pooled(results: dict, name: str, scenario: CostScenario) -> pd.Series:  # type: ignore[type-arg]
    """Daily return of the equal-weight portfolio: mean over the assets trading that day."""
    frame = pd.concat({d: results[d][(name, scenario)].daily / CAPITAL for d in results}, axis=1)
    return frame.mean(axis=1, skipna=True).dropna().sort_index()


def _label(d: str) -> str:
    return d.removeprefix("mexc_").removesuffix("_min60").upper()


def main() -> int:  # noqa: PLR0912, PLR0915 (linear research flow)
    parser = argparse.ArgumentParser()
    parser.add_argument("--registry", type=Path, default=ROOT / "research/experiments/tsmom_xasset.jsonl")
    parser.add_argument("--out", type=Path, default=ROOT / "docs/research/TSMOM_XASSET_MEXC.md")
    parser.add_argument("--months", help="software smoke test only: comma list of YYYY-MM to keep")
    args = parser.parse_args()
    require_guards_intact(ROOT)
    cfg = load_config(ROOT / "config")
    registry = TrialRegistry(args.registry, load_hypotheses(ROOT / "research/hypotheses"))
    ds_names = list(DATASETS)
    data = {n: load_real_dataset(n, ROOT) for n in ds_names}
    specs = {n: load_spec(ROOT / "config/instruments" / data[n].spec_file) for n in ds_names}
    first = min(d.bars.index[0] for d in data.values())
    dev = {n: rnd._segments(data[n], first, rnd.DEV_END) for n in ds_names}
    holdout = {n: rnd._segments(data[n], rnd.DEV_END, rnd.HOLDOUT_END) for n in ds_names}
    if args.months:
        keep = set(args.months.split(","))
        dev = {n: [s for s in v if f"{s.start:%Y-%m}" in keep] for n, v in dev.items()}
        holdout = {n: [s for s in v if f"{s.start:%Y-%m}" in keep] for n, v in holdout.items()}
    by_hyp = {"H-RND_BASELINES": list(RND_BASELINES), "H-TSMOM_XASSET": list(RULES)}

    def reserve(region: str, segs: dict, groups: dict[str, list[str]]) -> dict[str, str]:  # type: ignore[type-arg]
        plans = {}
        for hyp, names in groups.items():
            digest = rnd._plan(hyp, region, ds_names, segs, names)
            count = len(names) * len(ds_names) * len(CostScenario)
            registry.reserve(hyp, digest, count, f"TSMOM cross-asset {region}: {names}")
            plans[hyp] = digest
        return plans

    def record(region: str, plans: dict[str, str], results: dict) -> None:  # type: ignore[type-arg]
        for d in ds_names:
            for (name, _scenario), series in results[d].items():
                entry = XASSET_CATALOG[name]
                signal = entry.make_signal()
                registry.record(
                    entry.hypothesis_id,
                    f"{name}@{d}:{region}",
                    family=signal.family,
                    params={**signal.params(), "stop_atr": entry.stop_atr, "atr_period": entry.atr_period},
                    split=Split.OUT_OF_SAMPLE,
                    report=rnd._aggregate(series, region),
                    plan_digest=plans[entry.hypothesis_id],
                )

    def run(region_segs: dict, names: list[str]) -> dict:  # type: ignore[type-arg]
        return {
            d: rnd._run_region(
                data[d], specs[d], region_segs[d], names, cfg, cfg.global_.seed, XASSET_CATALOG
            )
            for d in ds_names
        }

    # -- development ------------------------------------------------------------------------------
    plans = reserve("development", dev, by_hyp)
    names = [*RND_BASELINES, *RULES]
    res = run(dev, names)
    record("development", plans, res)

    asset_sharpes = [
        sharpe_per_period(res[d][(n, CostScenario.DEGRADED)].daily.to_numpy() / CAPITAL)
        for d in ds_names
        for n in RULES
    ]
    n_trials = len(RULES) * len(ds_names) + PRIOR_TRIALS
    pooled_rows, asset_rows, passed = [], [], []
    for n in RULES:
        reasons = []
        nets = {}
        for s in CostScenario:
            nets[s] = float(_pooled(res, n, s).sum() * CAPITAL)
        for s in STRESSED:
            bh = float(_pooled(res, "buy_and_hold_h", s).sum() * CAPITAL)
            if nets[s] <= 0 or nets[s] <= bh:
                reasons.append(f"portefeuille {s}: net {nets[s]:.2f} <= max(0, buy_and_hold {bh:.2f})")
        deg = _pooled(res, n, CostScenario.DEGRADED).to_numpy()
        try:
            dsr: float | None = deflated_sharpe(deg, asset_sharpes, n_trials).dsr
        except ValueError:
            dsr = None
        if dsr is None or dsr < rnd.DSR_PROMOTION:
            reasons.append(f"DSR {dsr if dsr is None else round(dsr, 3)} < {rnd.DSR_PROMOTION}")
        wins = 0
        for d in ds_names:
            cand = res[d][(n, CostScenario.STRESS)].net
            best = max(res[d][(b, CostScenario.STRESS)].net for b in RND_BASELINES)
            win = cand > 0 and cand > best
            wins += win
            dd = res[d][(n, CostScenario.DEGRADED)]
            asset_rows.append(
                {
                    "actif": _label(d),
                    "règle": n,
                    "net DEGRADED": round(dd.net, 2),
                    "net STRESS": round(cand, 2),
                    "buy & hold STRESS": round(res[d][("buy_and_hold_h", CostScenario.STRESS)].net, 2),
                    "trades": dd.trades,
                    "Sharpe ann.": round(
                        sharpe_per_period(dd.daily.to_numpy() / CAPITAL) * math.sqrt(365), 2
                    ),
                    "bat sa référence (STRESS)": "oui" if win else "non",
                }
            )
        if wins < MIN_ASSETS:
            reasons.append(f"bat sa référence sur {wins}/{len(ds_names)} actifs < {MIN_ASSETS}")
        if not reasons:
            passed.append(n)
        pooled_rows.append(
            {
                "règle": n,
                "net BASE": round(nets[CostScenario.BASE], 2),
                "net DEGRADED": round(nets[CostScenario.DEGRADED], 2),
                "net STRESS": round(nets[CostScenario.STRESS], 2),
                "Sharpe ann.": round(sharpe_per_period(deg) * math.sqrt(365), 2),
                "DSR": None if dsr is None else round(dsr, 3),
                "actifs gagnants": f"{wins}/{len(ds_names)}",
                "verdict": "HOLDOUT" if not reasons else "REJECTED",
                "raisons": "; ".join(reasons),
            }
        )
    base_rows = [
        {
            "référence": b,
            **{f"net {s.value}": round(float(_pooled(res, b, s).sum() * CAPITAL), 2) for s in CostScenario},
        }
        for b in RND_BASELINES
    ]

    # -- holdout: only for rules that passed every development criterion ---------------------------
    holdout_rows = []
    if passed:
        groups = {"H-RND_BASELINES": list(RND_BASELINES), "H-TSMOM_XASSET": passed}
        hplans = reserve("holdout", holdout, groups)
        hres = run(holdout, [*RND_BASELINES, *passed])
        record("holdout", hplans, hres)
        for n in passed:
            for s in STRESSED:
                holdout_rows.append(
                    {
                        "règle": n,
                        "scénario": s.value,
                        "net portefeuille": round(float(_pooled(hres, n, s).sum() * CAPITAL), 2),
                        "buy & hold": round(float(_pooled(hres, "buy_and_hold_h", s).sum() * CAPITAL), 2),
                    }
                )

    corr = pd.concat(
        {_label(d): res[d][("xa_tsmom_4w_long", CostScenario.DEGRADED)].daily for d in ds_names}, axis=1
    ).corr()
    upper = corr.to_numpy()[np.triu_indices(len(ds_names), 1)]
    lines = [
        "# Réplication multi-actifs du momentum à 4 semaines (MEXC, barres horaires)",
        "",
        "> Simulation historique sur données réelles MEXC. Specs et frais observés le 2026-10-22 appliqués",
        "> rétroactivement, frais relevés au plancher public 0,01 % / 0,04 % là où MEXC affiche 0 % ;",
        "> funding **supposé adverse** (0,01 % par 8 h payé par toute position) avant les observations.",
        "> Un résultat passé simulé n'est pas une promesse de résultat futur.",
        "",
        f"Commande : `poetry run python -I scripts/run_tsmom_xasset.py` ; version de résultats"
        f" {dualquant.RESULTS_VERSION} ; registre `{args.registry.name}` (tête"
        f" `{registry.head_digest()[:16]}`). Hypothèse : `research/hypotheses/H-TSMOM_XASSET.yaml`.",
        "",
        "## Données",
        "",
        *[
            f"- {data[d].description} ; développement {len(dev[d])} mois ({dev[d][0].start:%Y-%m} →"
            f" {dev[d][-1].start:%Y-%m}) ; holdout verrouillé {len(holdout[d])} mois."
            for d in ds_names
        ],
        "",
        "## Portefeuille équipondéré (critère principal, développement)",
        "",
        f"Net en USD pour 1 000 USD par actif (moyenne journalière des actifs actifs ce jour-là). DSR sur"
        f" les rendements journaliers DEGRADED du portefeuille, N = {n_trials} essais ({len(RULES)} règles"
        f" x {len(ds_names)} actifs + {PRIOR_TRIALS} antérieurs), variance des Sharpe estimée sur les"
        f" {len(asset_sharpes)} séries par actif.",
        "",
        pd.DataFrame(pooled_rows).to_markdown(index=False),
        "",
        pd.DataFrame(base_rows).to_markdown(index=False),
        "",
        "## Par actif (développement)",
        "",
        pd.DataFrame(asset_rows).to_markdown(index=False),
        "",
        f"Corrélation des PnL journaliers de `xa_tsmom_4w_long` entre actifs : médiane"
        f" {float(np.median(upper)):.2f}, min {float(upper.min()):.2f}, max {float(upper.max()):.2f}.",
        "",
        "## Holdout",
        "",
        (
            pd.DataFrame(holdout_rows).to_markdown(index=False)
            if holdout_rows
            else "Aucune règle n'a passé tous les critères de développement : le holdout reste **fermé**."
        ),
        "",
    ]
    out = args.out
    out.write_text("\n".join(lines), encoding="utf-8")
    print(f"report written to {out}; {len(passed)} rule(s) passed development")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
