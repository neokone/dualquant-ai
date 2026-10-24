"""Weekly cross-sectional momentum on 9 MEXC perpetuals (research/hypotheses/H-XSMOM_WEEKLY.yaml).

Pre-registered before any computation (the hypothesis file states the rules, costs and criteria):
the plan of each region is reserved in the trial registry before it is simulated, and the holdout
(2025-05-01 -> 2026-09-30) opens only for a rule that passes every development criterion.

DSR: the trial Sharpe variance comes from the 2 rules here plus the 14 per-asset momentum trials of
H-TSMOM_XASSET (development, DEGRADED, research/experiments/tsmom_xasset.jsonl); the trial count
is 2 + 150 earlier trend and momentum trials.

Output: research/experiments/xsmom_weekly_results.json and docs/research/XSMOM_WEEKLY_MEXC.md.

Usage: poetry run python -I scripts/run_xsmom_weekly.py
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import dualquant  # noqa: E402
from dualquant.data.mexc import funding_series  # noqa: E402
from dualquant.data.snapshots import latest_snapshot, read_snapshot  # noqa: E402
from dualquant.instruments.specs import load_spec  # noqa: E402
from dualquant.research.datasets import RAW_MEXC, load_real_dataset  # noqa: E402
from dualquant.research.guards import require_guards_intact  # noqa: E402
from dualquant.research.registry import TrialRegistry, load_hypotheses  # noqa: E402
from dualquant.research.xsmom import (  # noqa: E402
    Costs,
    SimResult,
    equal_weight_targets,
    max_drawdown,
    momentum,
    rank_targets,
    simulate,
)
from dualquant.simulation.costs import SCENARIOS, CostScenario  # noqa: E402
from dualquant.statistics.overfitting import deflated_sharpe, sharpe_per_period  # noqa: E402

HYP = "H-XSMOM_WEEKLY"
ASSETS = ("btc", "eth", "sol", "xrp", "doge", "avax", "near", "aave", "zec")
RULES = {"xs_mom_4w_ls": True, "xs_mom_4w_long_abs": False}  # name -> allow_short
BASELINE = "buy_and_hold_ew"
LOOKBACK = pd.Timedelta(days=28)
STALENESS = pd.Timedelta(hours=3)
TOP_K = 3
CAPITAL = 1000.0
EXTRA_SLIP = {CostScenario.BASE: 0.0002, CostScenario.DEGRADED: 0.0005, CostScenario.STRESS: 0.0010}
ADVERSE = 0.0001
DEV_END = pd.Timestamp("2025-05-01", tz="UTC")
HOLDOUT_END = pd.Timestamp("2026-10-01", tz="UTC")
PRIOR_TRIALS = 150
DSR_MIN = 0.95


def load() -> tuple[pd.DataFrame, pd.DataFrame, dict[str, Any], dict[str, pd.Series], dict[str, str]]:
    opens, closes, specs, funding, manifests = {}, {}, {}, {}, {}
    for a in ASSETS:
        ds = load_real_dataset(f"mexc_{a}_usdt_min60", ROOT)
        bars = ds.bars[~ds.bars.index.duplicated(keep="first")]
        opens[a.upper()], closes[a.upper()] = bars["open"], bars["close"]
        specs[a.upper()] = load_spec(ROOT / "config/instruments" / ds.spec_file)
        manifest = latest_snapshot(ROOT / RAW_MEXC, f"{a.upper()}_USDT_funding_")
        frame = read_snapshot(manifest)
        series = funding_series(frame, DEV_END, HOLDOUT_END)  # fails closed on a missing cycle
        funding[a.upper()] = pd.Series(
            [float(r) for _, r in series], index=pd.to_datetime([n for n, _ in series], utc=True)
        )
        manifests[a.upper()] = ds.name
    index = pd.date_range(
        min(s.index[0] for s in opens.values()), max(s.index[-1] for s in opens.values()), freq="1h", tz="UTC"
    )
    o = pd.DataFrame({k: v.reindex(index) for k, v in opens.items()})
    c = pd.DataFrame({k: v.reindex(index) for k, v in closes.items()})
    return o, c, specs, funding, manifests


def costs_for(scenario: CostScenario, specs: dict[str, Any]) -> Costs:
    m = SCENARIOS[scenario]
    half = {a: float(s.typical_spread_ticks * s.tick_size) / 2 * float(m.spread) for a, s in specs.items()}
    fee = max(float(s.taker_fee) for s in specs.values()) * float(m.fees)
    return Costs(fee, half, EXTRA_SLIP[scenario], float(m.carry), ADVERSE)


def stats(res: SimResult) -> dict[str, Any]:
    r = res.daily.to_numpy() / CAPITAL
    years = res.daily.groupby(res.daily.index.year).sum()
    return {
        "net_usd": round(res.net, 2),
        "sharpe_annualised": round(sharpe_per_period(r) * math.sqrt(365), 3),
        "max_drawdown_usd": round(max_drawdown(res.daily), 2),
        "costs_usd": round(res.fees, 2),
        "funding_usd": round(res.funding, 2),
        "turnover_usd": round(res.turnover_usd, 0),
        "trades": res.trades,
        "rebalances": res.rebalances,
        "deferred": res.deferred,
        "mean_gross_exposure": round(float(np.mean(res.exposure)), 3) if res.exposure else 0.0,
        "net_by_year": {str(y): round(float(v), 2) for y, v in years.items()},
        "days": len(r),
    }


def plan_digest(region: str, start: pd.Timestamp, end: pd.Timestamp, manifests: dict[str, str]) -> str:
    body = {
        "h": HYP,
        "region": region,
        "start": str(start),
        "end": str(end),
        "rules": sorted(RULES),
        "scenarios": [s.value for s in CostScenario],
        "datasets": manifests,
        "extra_slip": {k.value: v for k, v in EXTRA_SLIP.items()},
        "results": dualquant.RESULTS_VERSION,
        "capital": CAPITAL,
    }
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()[:24]


# ZEC's two registry rows carry no Sharpe (undefined at record time); the published per-asset
# table of docs/research/TSMOM_XASSET_MEXC.md gives them (annualised, DEGRADED, development)
ZEC_FROM_DOC = {"xa_tsmom_4w_long": -0.13, "xa_tsmom_4w_ls": -0.27}


def prior_sharpes() -> list[float]:
    rows = [json.loads(line) for line in (ROOT / "research/experiments/tsmom_xasset.jsonl").open()]
    vals = []
    for r in rows:
        name = str(r.get("strategy", ""))
        if r.get("hypothesis_id") != "H-TSMOM_XASSET" or r.get("scenario") != "DEGRADED":
            continue
        if not name.endswith(":development"):
            continue
        annual = r.get("sharpe_annualised")
        if annual is None and "@mexc_zec_" in name:
            annual = ZEC_FROM_DOC[name.split("@", maxsplit=1)[0]]
        if annual is None:
            raise SystemExit(f"no Sharpe for prior trial {name}")
        vals.append(annual / math.sqrt(365))
    if len(vals) != 14:
        raise SystemExit(f"expected 14 prior H-TSMOM_XASSET trials, found {len(vals)}")
    return vals


def run_region(
    o: pd.DataFrame,
    c: pd.DataFrame,
    specs: dict[str, Any],
    funding: dict[str, pd.Series],
    start: pd.Timestamp,
    end: pd.Timestamp,
) -> dict[str, dict[str, SimResult]]:
    def scores(t: pd.Timestamp) -> dict[str, float]:
        s = momentum(c, t, LOOKBACK, STALENESS)
        return {a: v for a, v in s.items() if not math.isnan(o.at[t, a])}  # tradable at t

    cache: dict[pd.Timestamp, dict[str, float]] = {}

    def cached(t: pd.Timestamp) -> dict[str, float]:
        if t not in cache:
            cache[t] = scores(t)
        return cache[t]

    targets = {
        **{
            n: (lambda t, short=short: rank_targets(cached(t), TOP_K, allow_short=short))
            for n, short in RULES.items()
        },
        BASELINE: lambda t: equal_weight_targets(cached(t)),
    }
    out: dict[str, dict[str, SimResult]] = {}
    for name, fn in targets.items():
        out[name] = {}
        for sc in CostScenario:
            out[name][sc.value] = simulate(
                o,
                c,
                fn,
                start=start,
                end=end,
                capital=CAPITAL,
                costs=costs_for(sc, specs),
                funding=funding,
                observed_from=DEV_END,
            )
    return out


def verdict(name: str, res: dict[str, dict[str, SimResult]], dsr: float) -> list[str]:
    reasons = []
    for sc in ("DEGRADED", "STRESS"):
        if res[name][sc].net <= 0:
            reasons.append(f"net {sc} {res[name][sc].net:.2f} <= 0")
    deg = sharpe_per_period(res[name]["DEGRADED"].daily.to_numpy())
    bh = sharpe_per_period(res[BASELINE]["DEGRADED"].daily.to_numpy())
    if deg <= bh:
        reasons.append(
            f"Sharpe DEGRADED {deg * math.sqrt(365):.2f} <= buy_and_hold_ew {bh * math.sqrt(365):.2f}"
        )
    if dsr < DSR_MIN:
        reasons.append(f"DSR {dsr:.3f} < {DSR_MIN}")
    yearly = res[name]["DEGRADED"].daily.groupby(res[name]["DEGRADED"].daily.index.year).sum()
    positive = sum(1 for y in (2021, 2022, 2023, 2024) if yearly.get(y, 0.0) > 0)
    if positive < 2:
        reasons.append(f"{positive}/4 calendar years 2021-2024 net positive under DEGRADED")
    return reasons


def table(region: dict[str, dict[str, SimResult]]) -> str:
    lines = [
        "| règle | net BASE | net DEGRADED | net STRESS | Sharpe DEGRADED | perte max DEGRADED | coûts DEGRADED | funding DEGRADED | transactions |",
        "|:--|--:|--:|--:|--:|--:|--:|--:|--:|",
    ]
    for name, by in region.items():
        d = stats(by["DEGRADED"])
        lines.append(
            f"| {name} | {by['BASE'].net:.2f} | {by['DEGRADED'].net:.2f} | {by['STRESS'].net:.2f} | "
            f"{d['sharpe_annualised']:.2f} | {d['max_drawdown_usd']:.2f} | {d['costs_usd']:.2f} | "
            f"{d['funding_usd']:.2f} | {d['trades']} |"
        )
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--registry", type=Path, default=ROOT / "research/experiments/xsmom_weekly.jsonl")
    ap.add_argument("--out", type=Path, default=ROOT / "research/experiments/xsmom_weekly_results.json")
    ap.add_argument("--doc", type=Path, default=ROOT / "docs/research/XSMOM_WEEKLY_MEXC.md")
    args = ap.parse_args()
    require_guards_intact(ROOT)
    registry = TrialRegistry(args.registry, load_hypotheses(ROOT / "research/hypotheses"))
    prior = prior_sharpes()
    o, c, specs, funding, manifests = load()
    first_ok = c.dropna(how="all").index[0] + LOOKBACK + pd.Timedelta(days=1)
    dev_start = first_ok.normalize() + pd.Timedelta(days=(7 - first_ok.weekday()) % 7)

    # -- development --------------------------------------------------------------------------
    plan = plan_digest("development", dev_start, DEV_END, manifests)
    registry.reserve(HYP, plan, len(RULES) * len(CostScenario), f"xs momentum development {sorted(RULES)}")
    dev = run_region(o, c, specs, funding, dev_start, DEV_END)
    trial_sharpes = [sharpe_per_period(dev[n]["DEGRADED"].daily.to_numpy() / CAPITAL) for n in RULES]
    trial_sharpes += prior
    n_trials = len(RULES) + PRIOR_TRIALS
    report: dict[str, Any] = {
        "hypothesis": HYP,
        "results_version": dualquant.RESULTS_VERSION,
        "datasets": manifests,
        "development": {"start": str(dev_start), "end": str(DEV_END), "plan": plan, "rules": {}},
        "n_trials": n_trials,
    }
    passed = []
    for name in [*RULES, BASELINE]:
        entry = {sc: stats(dev[name][sc]) for sc in dev[name]}
        if name in RULES:
            ds = deflated_sharpe(dev[name]["DEGRADED"].daily.to_numpy() / CAPITAL, trial_sharpes, n_trials)
            reasons = verdict(name, dev, ds.dsr)
            entry["dsr"] = {
                "dsr": round(ds.dsr, 4),
                "sr0_per_day": ds.benchmark_sharpe,
                "var": ds.trial_sharpe_variance,
            }
            entry["verdict"] = "PASS" if not reasons else "REJECTED"
            entry["reasons"] = reasons
            if not reasons:
                passed.append(name)
        report["development"]["rules"][name] = entry

    # -- holdout, only for a rule that passed -------------------------------------------------
    hold: dict[str, dict[str, SimResult]] | None = None
    if passed:
        hplan = plan_digest("holdout", DEV_END, HOLDOUT_END, manifests)
        registry.reserve(HYP, hplan, len(RULES) * len(CostScenario), f"xs momentum holdout {passed}")
        hold = run_region(o, c, specs, funding, DEV_END, HOLDOUT_END)
        report["holdout"] = {
            "start": str(DEV_END),
            "end": str(HOLDOUT_END),
            "plan": hplan,
            "rules": {n: {sc: stats(hold[n][sc]) for sc in hold[n]} for n in [*passed, BASELINE]},
        }
    report["passed_development"] = passed
    args.out.write_text(json.dumps(report, indent=1, sort_keys=True) + "\n")

    doc = [
        "# Momentum cross-sectionnel hebdomadaire (9 perpétuels MEXC)",
        "",
        "> Simulation historique sur données réelles MEXC (barres 1 h). Un résultat passé simulé n'est "
        "pas une promesse de résultat futur. Univers choisi le 2026-10-22 (survivants) : biais favorable.",
        "",
        f"Commande : `poetry run python -I scripts/run_xsmom_weekly.py` ; hypothèse `research/hypotheses/{HYP}.yaml` ; "
        f"plan de développement `{plan}` réservé avant calcul ; résultats `research/experiments/xsmom_weekly_results.json`.",
        "",
        f"## Développement ({dev_start:%Y-%m-%d} → {DEV_END:%Y-%m-%d}), 1 000 USD de capital fixe",
        "",
        table(dev),
        "",
    ]
    for name in RULES:
        e = report["development"]["rules"][name]
        doc.append(
            f"- `{name}` : **{e['verdict']}**, DSR {e['dsr']['dsr']:.3f} ({n_trials} essais)"
            + (f" ; raisons : {'; '.join(e['reasons'])}" if e["reasons"] else "")
        )
        doc.append(f"  - net DEGRADED par année : {e['DEGRADED']['net_by_year']}")
    bh_years = report["development"]["rules"][BASELINE]["DEGRADED"]["net_by_year"]
    doc.append(f"- `{BASELINE}` net DEGRADED par année : {bh_years}")
    doc.append("")
    if hold is not None:
        doc += [f"## Holdout ({DEV_END:%Y-%m-%d} → {HOLDOUT_END:%Y-%m-%d})", "", table(hold), ""]
    else:
        doc += [
            "## Holdout",
            "",
            "Aucune règle n'a passé tous les critères de développement : le holdout reste **fermé**.",
            "",
        ]
    args.doc.write_text("\n".join(doc))
    print(
        json.dumps(
            {"passed": passed, **{n: report["development"]["rules"][n].get("reasons") for n in RULES}},
            indent=1,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
