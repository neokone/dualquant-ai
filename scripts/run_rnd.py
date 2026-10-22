"""Strategy R&D on hourly MEXC bars: sourced hypotheses, monthly segments, locked holdout.

Each calendar month is an independent run (fresh account, fresh risk engine, 800 h of causal
warm-up) at a research capital of 1,000 USD: the protected limits (5 consecutive losses, daily
loss, drawdown, 100 USD notional) still apply inside every month, and the monthly restart
stands for the human review the risk model requires before trading resumes. Funding is the
observed MEXC series where it exists (from 2025-04-30); before that every position *pays* an
assumed 0.01 % per 8 h, long or short (adverse by construction, flagged).

Development region: months starting before 2025-05-01. Holdout: 2025-05 → 2026-09, observed
funding only, run only for candidates that pass every development criterion.

Usage: poetry run python -I scripts/run_rnd.py [--datasets mexc_btc_usdt_min60,mexc_eth_usdt_min60]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from collections import defaultdict
from dataclasses import dataclass, replace
from decimal import Decimal
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import dualquant  # noqa: E402
from dualquant.config.loader import load_config  # noqa: E402
from dualquant.engines.runner import EngineRunReport, EngineRunSpec, run_engine  # noqa: E402
from dualquant.instruments.specs import InstrumentSpec, Provenance, load_spec  # noqa: E402
from dualquant.research.datasets import RealDataset, load_real_dataset  # noqa: E402
from dualquant.research.guards import require_guards_intact  # noqa: E402
from dualquant.research.registry import Split, TrialRegistry, load_hypotheses  # noqa: E402
from dualquant.simulation.costs import CostScenario  # noqa: E402
from dualquant.statistics.metrics import MIN_TRADES_FOR_STATS  # noqa: E402
from dualquant.statistics.overfitting import deflated_sharpe, sharpe_per_period  # noqa: E402
from dualquant.strategies.catalog import (  # noqa: E402
    RND_BASELINES,
    RND_CATALOG,
    CatalogEntry,
    signal_strategy_factory,
)

DATASETS = ("mexc_btc_usdt_min60", "mexc_eth_usdt_min60")
DEV_END = pd.Timestamp("2025-05-01", tz="UTC")
HOLDOUT_END = pd.Timestamp("2026-10-01", tz="UTC")
WARMUP = pd.Timedelta(hours=800)  # longest look-back (672 h) plus the ATR and a margin
RESEARCH_CAPITAL = Decimal(1000)
ADVERSE_FUNDING = Decimal("0.0001")  # per 8 h, paid by longs *and* shorts before observations
PRIOR_TREND_TRIALS = 116  # real-data trials already charged to trend hypotheses (Phase 7 report)
DSR_PROMOTION = 0.95
LATENCY_NS = 100_000_000


@dataclass(frozen=True, slots=True)
class Segment:
    start: pd.Timestamp
    end: pd.Timestamp
    observed_funding: bool


@dataclass(slots=True)
class Series:
    """One configuration on one data set under one scenario, over a region's segments."""

    reports: list[EngineRunReport]
    daily: pd.Series  # daily net PnL (USD), segments concatenated

    @property
    def net(self) -> float:
        return float(sum(Decimal(r.net_pnl) for r in self.reports))

    @property
    def trades(self) -> int:
        return sum(r.metrics.trades if r.metrics else 0 for r in self.reports)

    def yearly(self) -> dict[int, float]:
        return {int(y): float(v) for y, v in self.daily.groupby(self.daily.index.year).sum().items()}

    def refusals(self) -> dict[str, int]:
        out: dict[str, int] = defaultdict(int)
        for r in self.reports:
            for k, v in r.decisions.items():
                if k.startswith(("REFUSED:", "FLATTEN:")):
                    out[k] += v
        return dict(sorted(out.items()))


def _segments(ds: RealDataset, start: pd.Timestamp, stop: pd.Timestamp) -> list[Segment]:
    first = (ds.bars.index[0] + WARMUP).ceil("D")
    month = pd.Timestamp(year=first.year, month=first.month, day=1, tz="UTC")
    if month < first:
        month += pd.offsets.MonthBegin(1)
    out = []
    while month < stop:
        nxt = month + pd.offsets.MonthBegin(1)
        if month >= start and nxt <= ds.bars.index[-1]:
            out.append(Segment(month, nxt, ds.funding_between(month, nxt) is not None))
        month = nxt
    return out


def _adverse(spec: InstrumentSpec) -> InstrumentSpec:
    provenance = {
        **spec.provenance,
        "carry_rate_long": Provenance.ASSUMPTION,
        "carry_rate_short": Provenance.ASSUMPTION,
    }
    return spec.model_copy(
        update={
            "carry_rate_long": ADVERSE_FUNDING,
            "carry_rate_short": ADVERSE_FUNDING,
            "provenance": provenance,
        }
    )


def _daily_pnl(report: EngineRunReport, start: pd.Timestamp, end: pd.Timestamp) -> pd.Series:
    days = pd.date_range(start, end - pd.Timedelta(days=1), freq="D", tz="UTC")
    if not report.equity_curve:
        return pd.Series(0.0, index=days)
    curve = pd.Series(
        [v for _, v in report.equity_curve],
        index=pd.to_datetime([t for t, _ in report.equity_curve], utc=True),
    )
    close = curve.groupby(curve.index.floor("D")).last().reindex(days).ffill().fillna(float(RESEARCH_CAPITAL))
    return close.diff().fillna(close.iloc[0] - float(RESEARCH_CAPITAL))


def _run_region(  # type: ignore[no-untyped-def]
    ds: RealDataset,
    spec: InstrumentSpec,
    segments: list[Segment],
    names: list[str],
    cfg,
    seed: int,
    catalog: dict[str, CatalogEntry] = RND_CATALOG,
) -> dict[tuple[str, CostScenario], Series]:
    acc: dict[tuple[str, CostScenario], Series] = {}
    adverse = _adverse(spec)
    for n_seg, seg in enumerate(segments, 1):
        frame = ds.bars[(ds.bars.index >= seg.start - WARMUP) & (ds.bars.index < seg.end)].copy()
        frame.attrs.update(ds.bars.attrs)
        funding = ds.funding_between(seg.start, seg.end) or ()
        for name in names:
            entry = catalog[name]
            label = f"{name}:{entry.make_signal().params()}:stop{entry.stop_atr}xATR{entry.atr_period}"
            for scenario in CostScenario:
                run = EngineRunSpec(
                    ds.engine_id,
                    spec if funding else adverse,
                    frame,
                    ds.freq,
                    RESEARCH_CAPITAL,
                    scenario,
                    seed,
                    LATENCY_NS,
                    signal_strategy_factory(
                        entry.make_signal,
                        ds.engine_id,
                        cfg.risk_a,
                        int(seg.start.value),
                        stop_atr=entry.stop_atr,
                        atr_period=entry.atr_period,
                    ),
                    label,
                    funding=funding,
                )
                report = run_engine(run)
                daily = _daily_pnl(report, seg.start, seg.end)
                key = (name, scenario)
                if key not in acc:
                    acc[key] = Series([], pd.Series(dtype=float))
                acc[key].reports.append(report)
                acc[key].daily = pd.concat([acc[key].daily, daily])
        print(f"{ds.name} {seg.start:%Y-%m} done ({n_seg}/{len(segments)})", flush=True)
    return acc


def _aggregate(series: Series, region: str) -> EngineRunReport:
    """One registry trial per configuration and scenario: the region's segments combined."""
    first = series.reports[0]
    run_id = hashlib.sha256(json.dumps([region, *[r.run_id for r in series.reports]]).encode()).hexdigest()[
        :24
    ]
    flags = sorted({f for r in series.reports for f in r.validation_flags})
    flags.append(
        f"SEGMENTED: {len(series.reports)} independent monthly runs, research capital {RESEARCH_CAPITAL} USD"
    )
    returns = series.daily.to_numpy() / float(RESEARCH_CAPITAL)
    sharpe = sharpe_per_period(returns) * math.sqrt(365) if len(returns) > 1 else None
    mdd = max((r.metrics.max_drawdown for r in series.reports if r.metrics), default=0.0)
    metrics = (
        replace(first.metrics, trades=series.trades, sharpe=sharpe, max_drawdown=mdd)
        if first.metrics
        else None
    )
    return replace(
        first,
        run_id=run_id,
        net_pnl=str(sum(Decimal(r.net_pnl) for r in series.reports)),
        bars=sum(r.bars for r in series.reports),
        metrics=metrics,
        validation_flags=tuple(flags),
        equity_curve=(),
    )


def _plan(
    hypothesis: str, region: str, ds_names: list[str], segments: dict[str, list[Segment]], names: list[str]
) -> str:
    body = {
        "h": hypothesis,
        "region": region,
        "datasets": {d: [f"{s.start:%Y-%m}" for s in segments[d]] for d in ds_names},
        "configs": names,
        "scenarios": [s.value for s in CostScenario],
        "results": dualquant.RESULTS_VERSION,
        "capital": str(RESEARCH_CAPITAL),
    }
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()[:24]


def _gate(
    cand: dict[CostScenario, Series], base: dict[CostScenario, list[Series]], dsr: float | None
) -> list[str]:
    """Pre-registered development criteria (docs/research/RND_HOURLY.md); empty list = pass."""
    reasons = []
    for scenario in (CostScenario.DEGRADED, CostScenario.STRESS):
        best = max(s.net for s in base[scenario])
        net = cand[scenario].net
        if net <= 0 or net <= best:
            reasons.append(f"{scenario}: net {net:.2f} <= max(0, best baseline {best:.2f})")
    deg = cand[CostScenario.DEGRADED]
    if deg.trades < MIN_TRADES_FOR_STATS:
        reasons.append(f"{deg.trades} trades < {MIN_TRADES_FOR_STATS}")
    years = deg.yearly()
    positive = sum(1 for v in years.values() if v > 0)
    if positive * 2 < len(years):
        reasons.append(f"positive in {positive}/{len(years)} years")
    if dsr is None or dsr < DSR_PROMOTION:
        reasons.append(f"DSR {dsr if dsr is None else round(dsr, 3)} < {DSR_PROMOTION}")
    return reasons


def _stop_widths(ds: RealDataset, end: pd.Timestamp) -> dict[float, float]:
    """Median protective-stop distance (share of price) for each stop setting, development bars."""
    bars = ds.bars[ds.bars.index < end]
    prev = bars["close"].shift()
    tr = pd.concat(
        [bars["high"] - bars["low"], (bars["high"] - prev).abs(), (bars["low"] - prev).abs()], axis=1
    ).max(axis=1)
    atr = tr.ewm(alpha=1 / 24, adjust=False).mean() / bars["close"]
    return {k: float((k * atr).median()) for k in sorted({e.stop_atr for e in RND_CATALOG.values()})}


def main() -> int:  # noqa: PLR0915 (linear research flow)
    parser = argparse.ArgumentParser()
    parser.add_argument("--datasets", default=",".join(DATASETS))
    parser.add_argument("--registry", type=Path, default=ROOT / "research/experiments/rnd_hourly.jsonl")
    parser.add_argument("--out", type=Path, default=ROOT / "docs/research/RND_HOURLY_MEXC.md")
    parser.add_argument("--months", help="software smoke test only: comma list of YYYY-MM to keep")
    args = parser.parse_args()
    require_guards_intact(ROOT)
    cfg = load_config(ROOT / "config")
    hypotheses = load_hypotheses(ROOT / "research/hypotheses")
    registry = TrialRegistry(args.registry, hypotheses)
    ds_names = args.datasets.split(",")
    data = {n: load_real_dataset(n, ROOT) for n in ds_names}
    specs = {n: load_spec(ROOT / "config/instruments" / data[n].spec_file) for n in ds_names}
    first_dev = min(d.bars.index[0] for d in data.values())
    dev = {n: _segments(data[n], first_dev, DEV_END) for n in ds_names}
    holdout = {n: _segments(data[n], DEV_END, HOLDOUT_END) for n in ds_names}
    if args.months:
        keep_months = set(args.months.split(","))
        dev = {n: [s for s in v if f"{s.start:%Y-%m}" in keep_months] for n, v in dev.items()}
    by_hyp: dict[str, list[str]] = defaultdict(list)
    for name, entry in RND_CATALOG.items():
        by_hyp[entry.hypothesis_id].append(name)

    def reserve(
        region: str, segs: dict[str, list[Segment]], names_by_hyp: dict[str, list[str]]
    ) -> dict[str, str]:
        plans = {}
        for hyp, names in names_by_hyp.items():
            digest = _plan(hyp, region, ds_names, segs, names)
            registry.reserve(
                hyp, digest, len(names) * len(ds_names) * len(CostScenario), f"R&D hourly {region}: {names}"
            )
            plans[hyp] = digest
        return plans

    recorded: set[str] = set()

    def record(
        region: str, plans: dict[str, str], results: dict[str, dict[tuple[str, CostScenario], Series]]
    ) -> None:
        split = Split.OUT_OF_SAMPLE  # every month is evaluated with fixed, pre-registered parameters
        for d in ds_names:
            for (name, _scenario), series in results[d].items():
                entry = RND_CATALOG[name]
                signal = entry.make_signal()
                trial = registry.record(
                    entry.hypothesis_id,
                    f"{name}@{d}:{region}",
                    family=signal.family,
                    params={**signal.params(), "stop_atr": entry.stop_atr, "atr_period": entry.atr_period},
                    split=split,
                    report=_aggregate(series, region),
                    plan_digest=plans[entry.hypothesis_id],
                )
                recorded.add(trial.trial_id)

    # -- development region --------------------------------------------------------------------
    plans = reserve("development", dev, by_hyp)
    names = list(RND_CATALOG)
    results = {d: _run_region(data[d], specs[d], dev[d], names, cfg, cfg.global_.seed) for d in ds_names}
    record("development", plans, results)

    candidates = [(d, n) for d in ds_names for n in names if n not in RND_BASELINES]
    deg_returns = {
        (d, n): results[d][(n, CostScenario.DEGRADED)].daily.to_numpy() / float(RESEARCH_CAPITAL)
        for d, n in candidates
    }
    trial_sharpes = [sharpe_per_period(r) for r in deg_returns.values()]
    n_trials = len(candidates) + PRIOR_TREND_TRIALS
    rows, passed = [], []
    for d, n in candidates:
        cand = {s: results[d][(n, s)] for s in CostScenario}
        base = {s: [results[d][(b, s)] for b in RND_BASELINES] for s in CostScenario}
        try:
            dsr = deflated_sharpe(deg_returns[(d, n)], trial_sharpes, n_trials).dsr
        except ValueError:
            dsr = None
        reasons = _gate(cand, base, dsr)
        if not reasons:
            passed.append((d, n))
        deg = cand[CostScenario.DEGRADED]
        years = deg.yearly()
        rows.append(
            {
                "données": d.removeprefix("mexc_").removesuffix("_min60").upper(),
                "config": n,
                "net BASE": round(cand[CostScenario.BASE].net, 2),
                "net DEGRADED": round(deg.net, 2),
                "net STRESS": round(cand[CostScenario.STRESS].net, 2),
                "trades": deg.trades,
                "années > 0": f"{sum(v > 0 for v in years.values())}/{len(years)}",
                "Sharpe ann.": round(sharpe_per_period(deg_returns[(d, n)]) * math.sqrt(365), 2),
                "DSR": None if dsr is None else round(dsr, 3),
                "verdict": "HOLDOUT" if not reasons else "REJECTED",
                "raisons": "; ".join(reasons),
            }
        )
    base_rows = [
        {
            "données": d.removeprefix("mexc_").removesuffix("_min60").upper(),
            "référence": b,
            "net BASE": round(results[d][(b, CostScenario.BASE)].net, 2),
            "net DEGRADED": round(results[d][(b, CostScenario.DEGRADED)].net, 2),
            "net STRESS": round(results[d][(b, CostScenario.STRESS)].net, 2),
            "trades": results[d][(b, CostScenario.DEGRADED)].trades,
        }
        for d in ds_names
        for b in RND_BASELINES
    ]
    activity = [
        {
            "données": d.removeprefix("mexc_").removesuffix("_min60").upper(),
            "config": n,
            "refus et fermetures du risque (DEGRADED)": results[d][(n, CostScenario.DEGRADED)].refusals()
            or "aucun",
        }
        for d in ds_names
        for n in names
        if n != "flat"
    ]

    # -- holdout: opened only for candidates that passed every development criterion -------------
    holdout_rows = []
    if passed:
        keep = {RND_CATALOG[n].hypothesis_id: [] for _, n in passed}
        for _, n in passed:
            if n not in keep[RND_CATALOG[n].hypothesis_id]:
                keep[RND_CATALOG[n].hypothesis_id].append(n)
        keep["H-RND_BASELINES"] = list(RND_BASELINES)
        hplans = reserve("holdout", holdout, keep)
        hnames = [n for ns in keep.values() for n in ns]
        hres = {
            d: _run_region(data[d], specs[d], holdout[d], hnames, cfg, cfg.global_.seed) for d in ds_names
        }
        record("holdout", hplans, hres)
        for d, n in passed:
            for s in (CostScenario.DEGRADED, CostScenario.STRESS):
                best = max(hres[d][(b, s)].net for b in RND_BASELINES)
                holdout_rows.append(
                    {
                        "données": d,
                        "config": n,
                        "scénario": s.value,
                        "net": round(hres[d][(n, s)].net, 2),
                        "meilleure référence": round(best, 2),
                        "trades": hres[d][(n, s)].trades,
                    }
                )

    trials = [t for t in registry.trials() if t.trial_id in recorded]
    widths = {d: _stop_widths(data[d], DEV_END) for d in ds_names}
    assumed = {d: sum(not s.observed_funding for s in dev[d]) for d in ds_names}
    lines = [
        "# R&D stratégies sur barres horaires MEXC (BTC, ETH)",
        "",
        "> Simulation historique sur données réelles MEXC. Spec et frais observés le 2026-10-22 appliqués",
        "> rétroactivement ; funding observé depuis le 2025-04-30, **supposé adverse** avant (0,01 % par 8 h",
        "> payé par toute position). Un résultat passé simulé n'est pas une promesse de résultat futur.",
        "",
        f"Commande : `poetry run python -I scripts/run_rnd.py` ; version de résultats {dualquant.RESULTS_VERSION} ;"
        f" registre `{args.registry.relative_to(ROOT) if args.registry.is_relative_to(ROOT) else args.registry.name}` (tête `{registry.head_digest()[:16]}`, {len(trials)} essais"
        " enregistrés par cette exécution). Protocole et sources : `docs/research/RND_HOURLY.md`.",
        "",
        "## Données et segments",
        "",
        *[
            f"- {data[d].description} ; développement : {len(dev[d])} mois ({dev[d][0].start:%Y-%m} → "
            f"{dev[d][-1].start:%Y-%m}), dont {assumed[d]} avec funding supposé ; holdout verrouillé :"
            f" {len(holdout[d])} mois ({holdout[d][0].start:%Y-%m} → {holdout[d][-1].start:%Y-%m})."
            for d in ds_names
        ],
        f"- Capital de recherche {RESEARCH_CAPITAL} USD par mois, limites protégées de `config/risk_limits.yaml`"
        " inchangées (notionnel ≤ 100 USD, donc l'entrée est plafonnée par le notionnel).",
        "",
        "## Références (développement)",
        "",
        pd.DataFrame(base_rows).to_markdown(index=False),
        "",
        "## Candidats (développement)",
        "",
        f"DSR sur les rendements journaliers DEGRADED, N = {n_trials} essais ({len(candidates)} configurations"
        f" de cette R&D + {PRIOR_TREND_TRIALS} essais déjà imputés aux hypothèses de tendance), variance des"
        f" Sharpe estimée sur les {len(candidates)} configurations.",
        "",
        pd.DataFrame(rows).to_markdown(index=False),
        "",
        "## Holdout",
        "",
        (
            pd.DataFrame(holdout_rows).to_markdown(index=False)
            if holdout_rows
            else "Aucun candidat n'a passé tous les critères de développement : le holdout reste **fermé**."
        ),
        "",
        "## Activité et limites de risque",
        "",
        pd.DataFrame(activity).to_markdown(index=False),
        "",
        "## Capital déployable",
        "",
        *[
            f"- {d} : distance médiane du stop {', '.join(f'{k:g} ATR = {v:.2%}' for k, v in widths[d].items())}"
            " du prix (développement)."
            for d in ds_names
        ],
        "- Avec 20 USD et 1 % de risque par position (0,18 USD utilisés), une position d'un contrat n'est"
        " permise que si la perte au stop plus les frais restent sous 0,18 USD : voir l'analyse de"
        " `docs/research/RND_HOURLY.md`.",
        "",
    ]
    args.out.write_text("\n".join(lines), encoding="utf-8")
    print(f"report written to {args.out}; {len(passed)} candidate(s) passed development")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
