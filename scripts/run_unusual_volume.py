"""Volume-shock event study and ablation (research/hypotheses/H-UNUSUAL_VOLUME.yaml, spec §13).

Pre-registered: the hypothesis file fixes the definition (robust z >= 4 of log USDT volume against
the 720 previous hourly bars, one event per asset per 24 h), the two rules (continuation and
reversal, held 24 h, 100 USD per event), the costs, the placebo (200 random-hour draws, seed
20261024) and the criteria. The development plan is reserved in the trial registry before any
simulation; the holdout opens only for a rule that passes every development criterion.

DSR: trial Sharpes of the 2 rules here, the 2 H-XSMOM_WEEKLY rules and the 14 H-TSMOM_XASSET
development trials; trial count 2 + 152 earlier trend and momentum trials.

Output: research/experiments/unusual_volume_results.json, docs/research/UNUSUAL_VOLUME_MEXC.md.

Usage: poetry run python -I scripts/run_unusual_volume.py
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
from dualquant.instruments.specs import load_spec  # noqa: E402
from dualquant.research.datasets import load_real_dataset  # noqa: E402
from dualquant.research.guards import require_guards_intact  # noqa: E402
from dualquant.research.registry import TrialRegistry, load_hypotheses  # noqa: E402
from dualquant.research.unusual import INTERPRETATION, events, time_to_normal, volume_shock  # noqa: E402
from dualquant.simulation.costs import SCENARIOS, CostScenario  # noqa: E402
from dualquant.statistics.overfitting import deflated_sharpe, sharpe_per_period  # noqa: E402

HYP = "H-UNUSUAL_VOLUME"
ASSETS = ("btc", "eth", "sol", "xrp", "doge", "avax", "near", "aave", "zec")
RULES = {"volume_shock_continuation": 1, "volume_shock_reversal": -1}
Z, WINDOW, HOLD, MIN_GAP = 4.0, 720, 24, pd.Timedelta(hours=24)
NOTIONAL, CAPITAL = 100.0, 1000.0
EXTRA_SLIP = {CostScenario.BASE: 0.0002, CostScenario.DEGRADED: 0.0005, CostScenario.STRESS: 0.0010}
FUNDING_8H = 0.0001
DEV_END = pd.Timestamp("2025-05-01", tz="UTC")
HOLDOUT_END = pd.Timestamp("2026-10-01", tz="UTC")
PLACEBOS, SEED = 200, 20261024
PRIOR_TRIALS = 152
DSR_MIN = 0.95


def load() -> dict[str, tuple[pd.DataFrame, Any, str]]:
    out = {}
    for a in ASSETS:
        ds = load_real_dataset(f"mexc_{a}_usdt_min60", ROOT)
        bars = ds.bars[~ds.bars.index.duplicated(keep="first")]
        out[a.upper()] = (bars, load_spec(ROOT / "config/instruments" / ds.spec_file), ds.name)
    return out


def trade_returns(bars: pd.DataFrame, at: pd.DatetimeIndex) -> pd.DataFrame:
    """Entry at the open of the bar after ``at``, exit at the open HOLD hours later (both must exist)."""
    entry_t = at + pd.Timedelta(hours=1)
    exit_t = entry_t + pd.Timedelta(hours=HOLD)
    opens = bars["open"]
    entry = opens.reindex(entry_t).to_numpy()
    exit_ = opens.reindex(exit_t).to_numpy()
    ok = ~(np.isnan(entry) | np.isnan(exit_))
    return pd.DataFrame({"entry": entry, "exit": exit_, "exit_t": exit_t, "ok": ok}, index=at)


def cost_frac(spec: Any, price: np.ndarray, sc: CostScenario) -> np.ndarray:
    m = SCENARIOS[sc]
    half = float(spec.typical_spread_ticks * spec.tick_size) / 2 * float(m.spread) / price
    return 2 * (float(spec.taker_fee) * float(m.fees) + half + EXTRA_SLIP[sc])


def pnl(direction: np.ndarray, tr: pd.DataFrame, spec: Any, sc: CostScenario) -> np.ndarray:
    gross = direction * (tr["exit"].to_numpy() / tr["entry"].to_numpy() - 1)
    funding = FUNDING_8H * (HOLD / 8) * float(SCENARIOS[sc].carry)
    return NOTIONAL * (gross - cost_frac(spec, tr["entry"].to_numpy(), sc) - funding)


def daily(exit_t: pd.Series, values: np.ndarray, start: pd.Timestamp, end: pd.Timestamp) -> pd.Series:
    days = pd.date_range(start.normalize(), end.normalize() - pd.Timedelta(days=1), freq="1D", tz="UTC")
    s = pd.Series(values, index=pd.DatetimeIndex(exit_t).normalize()).groupby(level=0).sum()
    return s.reindex(days, fill_value=0.0)


def plan_digest(region: str, manifests: dict[str, str]) -> str:
    body = {
        "h": HYP,
        "region": region,
        "rules": sorted(RULES),
        "z": Z,
        "window": WINDOW,
        "hold": HOLD,
        "datasets": manifests,
        "placebos": PLACEBOS,
        "seed": SEED,
        "results": dualquant.RESULTS_VERSION,
        "scenarios": [s.value for s in CostScenario],
        "extra_slip": {k.value: v for k, v in EXTRA_SLIP.items()},
    }
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()[:24]


ZEC_FROM_DOC = {"xa_tsmom_4w_long": -0.13, "xa_tsmom_4w_ls": -0.27}


def prior_sharpes() -> list[float]:
    vals = []
    for line in (ROOT / "research/experiments/tsmom_xasset.jsonl").open():
        r = json.loads(line)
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
    xs = json.loads((ROOT / "research/experiments/xsmom_weekly_results.json").read_text())
    for rule in ("xs_mom_4w_ls", "xs_mom_4w_long_abs"):
        vals.append(xs["development"]["rules"][rule]["DEGRADED"]["sharpe_annualised"] / math.sqrt(365))
    if len(vals) != 16:
        raise SystemExit(f"expected 16 prior trial Sharpes, found {len(vals)}")
    return vals


def region(
    data: dict[str, tuple[pd.DataFrame, Any, str]],
    start: pd.Timestamp | None,
    end: pd.Timestamp,
    rng: np.random.Generator | None,
) -> dict[str, Any]:
    """Events, per-rule results and placebo distribution for entries in [start, end)."""
    per_rule: dict[str, dict[str, Any]] = {
        r: {sc.value: {"pnl": [], "exit": []} for sc in CostScenario} for r in RULES
    }
    placebo_sum = {r: np.zeros(PLACEBOS) for r in RULES}
    n_events, horizon, normal, skipped, starts = 0, {1: [], 4: [], 24: []}, [], 0, []
    for bars, spec, _ in data.values():
        shock = volume_shock(bars, WINDOW)
        eligible = shock[(shock["quality"] == "OK") & shock["volume_z"].notna() & (shock["ret"] != 0)]
        first = eligible.index[0] if len(eligible) else None
        lo = first if start is None else max(first, start) if first is not None else start
        if lo is None:
            continue
        starts.append(lo)
        last_entry = end - pd.Timedelta(hours=HOLD + 2)
        ev = events(shock, Z, MIN_GAP)
        ev = ev[(ev.index >= lo) & (ev.index <= last_entry)]
        tr = trade_returns(bars, ev.index)
        skipped += int((~tr["ok"]).sum())
        ev, tr = ev[tr["ok"].to_numpy()], tr[tr["ok"].to_numpy()]
        n_events += len(ev)
        d = np.sign(ev["ret"].to_numpy())
        for h in horizon:
            fwd = bars["open"].reindex(ev.index + pd.Timedelta(hours=1 + h)).to_numpy()
            r = d * (fwd / tr["entry"].to_numpy() - 1)
            horizon[h] += [float(x) for x in r if not np.isnan(x)]
        normal += [t for t in (time_to_normal(shock, at) for at in ev.index) if t is not None]
        for rule, sign in RULES.items():
            for sc in CostScenario:
                per_rule[rule][sc.value]["pnl"] += list(pnl(sign * d, tr, spec, sc))
                per_rule[rule][sc.value]["exit"] += list(tr["exit_t"])
        if rng is None or not len(ev):
            continue
        pool = eligible[(eligible.index >= lo) & (eligible.index <= last_entry)]
        ptr = trade_returns(bars, pool.index)
        pool, ptr = pool[ptr["ok"].to_numpy()], ptr[ptr["ok"].to_numpy()]
        pd_dir = np.sign(pool["ret"].to_numpy())
        deg = {rule: pnl(sign * pd_dir, ptr, spec, CostScenario.DEGRADED) for rule, sign in RULES.items()}
        for k in range(PLACEBOS):
            pick = rng.choice(len(pool), size=len(ev), replace=False)
            for rule in RULES:
                placebo_sum[rule][k] += float(deg[rule][pick].sum())
    lo_all = min(starts)
    out: dict[str, Any] = {
        "start": str(lo_all),
        "end": str(end),
        "events": n_events,
        "skipped_missing_bars": skipped,
        "rules": {},
    }
    out["event_study"] = {
        f"+{h}h": {
            "mean_directional_return": float(np.mean(v)),
            "t_stat": float(np.mean(v) / (np.std(v, ddof=1) / math.sqrt(len(v)))),
            "n": len(v),
        }
        for h, v in horizon.items()
        if len(v) > 1
    }
    out["median_hours_to_normal_volume"] = float(np.median(normal)) if normal else None
    for rule in RULES:
        entry: dict[str, Any] = {}
        for sc in CostScenario:
            vals = np.array(per_rule[rule][sc.value]["pnl"])
            dser = daily(pd.Series(per_rule[rule][sc.value]["exit"]), vals, lo_all, end)
            years = dser.groupby(dser.index.year).sum()
            peak = dser.cumsum().cummax()
            entry[sc.value] = {
                "net_usd": round(float(vals.sum()), 2),
                "mean_per_event_usd": round(float(vals.mean()), 4) if len(vals) else None,
                "win_rate": round(float((vals > 0).mean()), 3) if len(vals) else None,
                "sharpe_annualised": round(sharpe_per_period(dser.to_numpy() / CAPITAL) * math.sqrt(365), 3),
                "max_drawdown_usd": round(float((peak - dser.cumsum()).max()), 2),
                "net_by_year": {str(y): round(float(v), 2) for y, v in years.items()},
                "_daily": dser,
            }
        if rng is not None:
            mean_placebo = placebo_sum[rule] / max(n_events, 1)
            entry["placebo_mean_per_event_DEGRADED"] = {
                "q05": round(float(np.quantile(mean_placebo, 0.05)), 4),
                "q50": round(float(np.quantile(mean_placebo, 0.50)), 4),
                "q95": round(float(np.quantile(mean_placebo, 0.95)), 4),
            }
            ev_mean = entry["DEGRADED"]["mean_per_event_usd"]
            entry["placebo_share_at_or_above_event"] = round(float(np.mean(mean_placebo >= ev_mean)), 3)
        out["rules"][rule] = entry
    return out


def verdict(entry: dict[str, Any], dsr: float) -> list[str]:
    reasons = []
    for sc in ("DEGRADED", "STRESS"):
        if entry[sc]["net_usd"] <= 0:
            reasons.append(f"net {sc} {entry[sc]['net_usd']:.2f} <= 0")
    if entry["DEGRADED"]["mean_per_event_usd"] <= entry["placebo_mean_per_event_DEGRADED"]["q95"]:
        reasons.append(
            f"mean per event {entry['DEGRADED']['mean_per_event_usd']:.4f} <= placebo q95 "
            f"{entry['placebo_mean_per_event_DEGRADED']['q95']:.4f}"
        )
    if dsr < DSR_MIN:
        reasons.append(f"DSR {dsr:.3f} < {DSR_MIN}")
    years = entry["DEGRADED"]["net_by_year"]
    positive = sum(1 for y in ("2021", "2022", "2023", "2024") if years.get(y, 0.0) > 0)
    if positive < 2:
        reasons.append(f"{positive}/4 calendar years 2021-2024 net positive under DEGRADED")
    return reasons


def strip(d: Any) -> Any:
    if isinstance(d, dict):
        return {k: strip(v) for k, v in d.items() if not k.startswith("_")}
    return d


def table(reg: dict[str, Any]) -> str:
    lines = [
        "| règle | événements | net BASE | net DEGRADED | net STRESS | moyenne/événement DEGRADED | placebo q95 | Sharpe DEGRADED | perte max DEGRADED |",
        "|:--|--:|--:|--:|--:|--:|--:|--:|--:|",
    ]
    for rule, e in reg["rules"].items():
        q95 = e.get("placebo_mean_per_event_DEGRADED", {}).get("q95", "-")
        lines.append(
            f"| {rule} | {reg['events']} | {e['BASE']['net_usd']:.2f} | {e['DEGRADED']['net_usd']:.2f} | "
            f"{e['STRESS']['net_usd']:.2f} | {e['DEGRADED']['mean_per_event_usd']:.4f} | {q95} | "
            f"{e['DEGRADED']['sharpe_annualised']:.2f} | {e['DEGRADED']['max_drawdown_usd']:.2f} |"
        )
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--registry", type=Path, default=ROOT / "research/experiments/unusual_volume.jsonl")
    ap.add_argument("--out", type=Path, default=ROOT / "research/experiments/unusual_volume_results.json")
    ap.add_argument("--doc", type=Path, default=ROOT / "docs/research/UNUSUAL_VOLUME_MEXC.md")
    args = ap.parse_args()
    require_guards_intact(ROOT)
    registry = TrialRegistry(args.registry, load_hypotheses(ROOT / "research/hypotheses"))
    prior = prior_sharpes()
    data = load()
    manifests = {k: v[2] for k, v in data.items()}

    plan = plan_digest("development", manifests)
    registry.reserve(HYP, plan, len(RULES) * len(CostScenario), f"volume shock development {sorted(RULES)}")
    dev = region(data, None, DEV_END, np.random.default_rng(SEED))
    sharpes = [sharpe_per_period(dev["rules"][r]["DEGRADED"]["_daily"].to_numpy() / CAPITAL) for r in RULES]
    sharpes += prior
    n_trials = len(RULES) + PRIOR_TRIALS
    passed = []
    for rule in RULES:
        e = dev["rules"][rule]
        ds = deflated_sharpe(e["DEGRADED"]["_daily"].to_numpy() / CAPITAL, sharpes, n_trials)
        e["dsr"] = {
            "dsr": round(ds.dsr, 4),
            "sr0_per_day": ds.benchmark_sharpe,
            "var": ds.trial_sharpe_variance,
        }
        e["reasons"] = verdict(e, ds.dsr)
        e["verdict"] = "PASS" if not e["reasons"] else "REJECTED"
        if not e["reasons"]:
            passed.append(rule)
    report: dict[str, Any] = {
        "hypothesis": HYP,
        "results_version": dualquant.RESULTS_VERSION,
        "datasets": manifests,
        "plan": plan,
        "n_trials": n_trials,
        "interpretation": INTERPRETATION,
        "development": strip(dev),
        "passed_development": passed,
        "incomplete": [
            "large trades, aggressor imbalance, book imbalance: no multi-year history",
            "open interest: no history; never rebuilt from candles",
        ],
    }
    hold = None
    if passed:
        hplan = plan_digest("holdout", manifests)
        registry.reserve(HYP, hplan, len(RULES) * len(CostScenario), f"volume shock holdout {passed}")
        hold = region(data, DEV_END, HOLDOUT_END, None)
        report["holdout"] = strip(hold)
    args.out.write_text(json.dumps(report, indent=1, sort_keys=True, default=str) + "\n")

    es = dev["event_study"]
    doc = [
        "# Mouvements inhabituels : chocs de volume sur 9 perpétuels MEXC (spec §13)",
        "",
        "> Simulation historique sur données réelles MEXC (barres 1 h). Un résultat passé simulé n'est pas une "
        "promesse de résultat futur. Univers choisi le 2026-10-22 (survivants) : biais favorable.",
        "",
        f"Commande : `poetry run python -I scripts/run_unusual_volume.py` ; hypothèse `research/hypotheses/{HYP}.yaml` "
        f"(engagée avant tout calcul) ; plan `{plan}` réservé avant calcul ; résultats "
        "`research/experiments/unusual_volume_results.json`.",
        "",
        f"Interprétation fixée : {INTERPRETATION}.",
        "",
        f"## Développement ({dev['start'][:10]} → {DEV_END:%Y-%m-%d})",
        "",
        f"{dev['events']} événements (z >= {Z:g}, un par actif et par 24 h) ; {dev['skipped_missing_bars']} écartés faute de barre "
        f"d'entrée ou de sortie ; retour du volume sous z = 1 en {dev['median_hours_to_normal_volume']} h (médiane).",
        "",
        "Étude d'événement (rendement brut dans la direction de la barre de l'événement, entrée à l'ouverture suivante) :",
        "",
        "| horizon | rendement moyen | t | n |",
        "|:--|--:|--:|--:|",
        *[
            f"| {h} | {v['mean_directional_return']:.5f} | {v['t_stat']:.2f} | {v['n']} |"
            for h, v in es.items()
        ],
        "",
        table(dev),
        "",
    ]
    for rule in RULES:
        e = report["development"]["rules"][rule]
        doc.append(
            f"- `{rule}` : **{e['verdict']}**, DSR {e['dsr']['dsr']:.3f} ({n_trials} essais), part des placebos "
            f"au moins aussi bons : {e['placebo_share_at_or_above_event']}"
            + (f" ; raisons : {'; '.join(e['reasons'])}" if e["reasons"] else "")
        )
        doc.append(f"  - net DEGRADED par année : {e['DEGRADED']['net_by_year']}")
    doc += ["", "## Holdout", ""]
    if hold is not None:
        doc += [table(hold), ""]
    else:
        doc += ["Aucune règle n'a passé tous les critères de développement : le holdout reste **fermé**.", ""]
    doc += [
        "## Tests incomplets",
        "",
        "- Grosses transactions, déséquilibre acheteur/vendeur et déséquilibre du carnet : fonctions écrites et testées "
        "(`src/dualquant/research/unusual.py`), mais aucune histoire de plusieurs années n'existe pour ces données ; "
        "test de valeur ajoutée **incomplet**.",
        "- Open interest : aucune histoire disponible ; jamais reconstitué à partir des bougies ; test **incomplet**.",
        "",
    ]
    args.doc.write_text("\n".join(doc))
    print(
        json.dumps(
            {
                "events": dev["events"],
                "passed": passed,
                **{r: report["development"]["rules"][r]["reasons"] for r in RULES},
            },
            indent=1,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
