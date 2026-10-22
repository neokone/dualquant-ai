"""Measured paper/shadow differences from a session journal (spec §14, §23 Phase 8).

Reads only the journal (verified hash chain): no engine, no network. Every figure is a count or
a distribution of journaled observations; nothing is extrapolated.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import yaml

from dualquant.paper.journal import Journal
from dualquant.regimes.rules import RuleRegimeClassifier
from dualquant.strategies.signals import BarView


@dataclass(frozen=True, slots=True)
class PaperSummary:
    mode: str
    strategy: str
    source: str
    started_at: str
    last_at: str | None
    ended: bool
    live_bars: int
    blocked: dict[str, int]
    lag_s: dict[str, float]
    source_errors: int
    recoveries: int
    gaps: int
    missing_bars: int
    revisions: int
    funding_waits: int
    funding_settlements: int
    resumes: int
    states_verified: int
    spread_ticks: dict[str, float]
    modelled_spread_ticks: float | None
    clock_skew_ms: dict[str, float]
    alerts: dict[str, int]
    regimes: dict[str, float]  # share of live bars per rule-regime label (protocol diversity)
    decisions: dict[str, int]
    decision_latency_ms: dict[str, float]  # data received -> decision taken, from the STATE audit
    kill_switch_trips: list[dict[str, str]]
    kill_switch_resets: list[dict[str, str]]
    equity: str | None
    net_position: str | None
    head: str


def _dist(values: list[float]) -> dict[str, float]:
    if not values:
        return {}
    a = np.asarray(values, dtype=float)
    return {
        "n": float(len(a)),
        "p50": float(np.percentile(a, 50)),
        "p95": float(np.percentile(a, 95)),
        "max": float(a.max()),
    }


def _regime_shares(warmup: list[list[float]], live: list[list[float]]) -> dict[str, float]:
    """Causal rule-regime labels: warmed up on the warm-up bars, counted on live bars only."""
    clf = RuleRegimeClassifier()
    for row in warmup:
        clf.update(BarView(row[1], row[2], row[3], row[4]))
    labels = Counter(str(clf.update(BarView(r[1], r[2], r[3], r[4])) or "UNDETERMINED") for r in live)
    total = sum(labels.values())
    return {k: v / total for k, v in sorted(labels.items())} if total else {}


def summarize(path: Path) -> PaperSummary:
    with Journal(path) as journal:
        records = list(journal.records())
        head = journal.head
    if not records or records[0]["kind"] != "SESSION_START":
        raise ValueError(f"{path} is not a paper session journal")
    start: dict[str, Any] = records[0]["body"]
    kinds = Counter(r["kind"] for r in records)
    bars = [r["body"] for r in records if r["kind"] == "BARS"]
    books = [r["body"] for r in records if r["kind"] == "BOOK"]
    states = [r["body"] for r in records if r["kind"] == "STATE"]
    alerts = Counter(r["body"]["kind"] for r in records if r["kind"] == "ALERT")
    audits = [s["audit"] for s in states if "audit" in s]
    trips = [
        {k: str(r["body"][k]) for k in ("scope", "key", "reason", "policy")}
        for r in records
        if r["kind"] == "KILL_SWITCH_TRIP"
    ]
    resets = [
        {k: str(r["body"][k]) for k in ("scope", "key", "operator", "reason")}
        for r in records
        if r["kind"] == "KILL_SWITCH_RESET"
    ]
    tick = None
    ticks = [b["spread_ticks"] for b in books if b["spread_ticks"] is not None]
    if books and books[0]["spread_ticks"]:
        tick = books[0]["spread"] / books[0]["spread_ticks"]
    last_at = next(
        (r["body"].get("at") or r["body"].get("processed_at") for r in reversed(records) if r["body"]),
        None,
    )
    return PaperSummary(
        mode=start["config"]["mode"],
        strategy=start["config"]["strategy"],
        source=start["source"],
        started_at=start["started_at"],
        last_at=last_at,
        ended=kinds["SESSION_END"] > 0,
        live_bars=len(bars),
        blocked=dict(Counter(str(b["blocked"]) for b in bars if b["blocked"] is not None)),
        lag_s=_dist([float(b["lag_s"]) for b in bars]),
        source_errors=kinds["SOURCE_ERROR"],
        recoveries=kinds["SOURCE_RECOVERED"],
        gaps=kinds["DATA_GAP"],
        missing_bars=sum(int(r["body"]["missing"]) for r in records if r["kind"] == "DATA_GAP"),
        revisions=kinds["BAR_REVISED"],
        funding_waits=kinds["FUNDING_WAIT"],
        funding_settlements=sum(len(r["body"]["settlements"]) for r in records if r["kind"] == "FUNDING"),
        resumes=kinds["SESSION_RESUMED"],
        states_verified=sum(
            int(r["body"]["states_verified"]) for r in records if r["kind"] == "SESSION_RESUMED"
        ),
        spread_ticks=_dist([float(t) for t in ticks]),
        modelled_spread_ticks=(books[0]["modelled_spread"] / tick) if books and tick else None,
        clock_skew_ms=_dist([float(b["clock_skew_ms"]) for b in books if "clock_skew_ms" in b]),
        alerts=dict(alerts),
        regimes=_regime_shares(start["warmup"], [row for b in bars for row in b["rows"]]),
        decisions=states[-1]["decisions"] if states else {},
        decision_latency_ms=_dist(
            [
                (pd.Timestamp(a["decided_at"]) - pd.Timestamp(a["data_received_at"])).total_seconds() * 1e3
                for a in audits
            ]
        ),
        kill_switch_trips=trips,
        kill_switch_resets=resets,
        equity=states[-1]["equity"] if states else None,
        net_position=states[-1]["net_position"] if states else None,
        head=head,
    )


def to_markdown(s: PaperSummary) -> str:
    def dist(d: dict[str, float], unit: str) -> str:
        if not d:
            return "aucune observation"
        return (
            f"médiane {d['p50']:.3g} {unit}, p95 {d['p95']:.3g} {unit}, max {d['max']:.3g} {unit}"
            f" (n = {int(d['n'])})"
        )

    modelled = "N/A" if s.modelled_spread_ticks is None else f"{s.modelled_spread_ticks:.3g}"
    trips = "".join(f" ; {t['scope']}:{t['key']} ({t['reason']})" for t in s.kill_switch_trips)
    resets = "".join(
        f" ; {r['scope']}:{r['key']} par {r['operator']} ({r['reason']})" for r in s.kill_switch_resets
    )
    lines = [
        f"# Session {s.mode} — {s.strategy} sur {s.source}",
        "",
        "> Simulation sur flux réel : décisions et portefeuille **virtuels**, aucun ordre réel. Un prix",
        "> de référence n'est pas un prix d'exécution.",
        "",
        f"- Début {s.started_at}, dernière observation {s.last_at},"
        f" session {'terminée' if s.ended else 'en cours'}.",
        f"- Barres live traitées : {s.live_bars} ; entrées bloquées : {s.blocked or 'aucune'}.",
        f"- Retard de traitement après la clôture : {dist(s.lag_s, 's')}.",
        f"- Erreurs de source : {s.source_errors} (reprises : {s.recoveries}) ; trous : {s.gaps}"
        f" ({s.missing_bars} barres manquantes) ; barres révisées après traitement : {s.revisions}.",
        f"- Funding : {s.funding_settlements} règlements observés en direct,"
        f" {s.funding_waits} attentes de publication.",
        f"- Redémarrages : {s.resumes} ; états rejoués et vérifiés : {s.states_verified}.",
        f"- Spread observé : {dist(s.spread_ticks, 'ticks')} ; spread modélisé : {modelled} ticks.",
        f"- Horloge locale moins horodatage du carnet : {dist(s.clock_skew_ms, 'ms')}.",
        f"- Alertes : {s.alerts or 'aucune'}.",
        f"- Latence de décision (données reçues → décision) : {dist(s.decision_latency_ms, 'ms')}.",
        f"- Kill switch : {len(s.kill_switch_trips)} déclenchement(s){trips} ;"
        f" {len(s.kill_switch_resets)} remise(s) à zéro{resets}.",
        f"- Régimes (règles causales, part des barres live) : "
        f"{ {k: round(v, 3) for k, v in s.regimes.items()} or 'aucune barre' }.",
        f"- Décisions cumulées : {s.decisions} ; équité virtuelle {s.equity} USD ;"
        f" position nette {s.net_position}.",
        f"- Tête du journal : `{s.head[:16]}`.",
        "",
    ]
    return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class Criterion:
    name: str
    value: float | None
    threshold: float
    ok: bool


def _check(name: str, value: float | None, threshold: float, *, at_least: bool) -> Criterion:
    ok = value is not None and (value >= threshold if at_least else value <= threshold)
    return Criterion(name, value, threshold, ok)


def evaluate_protocol(summary: PaperSummary, protocol: Path) -> tuple[str, list[Criterion]]:
    """Apply a pre-registered protocol. Verdict: PASS, FAIL, or NOT_ELIGIBLE when the strategy
    has not passed the research gates (the criteria are still computed: software qualification)."""
    spec = yaml.safe_load(protocol.read_text(encoding="utf-8"))
    c = spec["criteria"]
    days = None
    if summary.last_at is not None:
        days = (pd.Timestamp(summary.last_at) - pd.Timestamp(summary.started_at)).total_seconds() / 86_400
    live = summary.live_bars
    late = summary.blocked.get("LATE_DATA", 0) / live if live else None
    regimes = sum(1 for k, v in summary.regimes.items() if k != "UNDETERMINED" and v >= c["min_regime_share"])
    spread = summary.spread_ticks.get("p50")
    ratio = (
        None
        if spread is None or not summary.modelled_spread_ticks
        else spread / summary.modelled_spread_ticks
    )
    results = [
        _check("durée (jours)", days, c["min_days"], at_least=True),
        _check("barres live", float(live), c["min_live_bars"], at_least=True),
        _check("part des barres en retard", late, c["max_late_share"], at_least=False),
        _check("pire retard (s)", summary.lag_s.get("max"), c["max_lag_s"], at_least=False),
        _check("retard p95 (s)", summary.lag_s.get("p95"), c["max_lag_p95_s"], at_least=False),
        _check("redémarrages vérifiés", float(summary.resumes), c["min_restarts_verified"], at_least=True),
        _check("entrées simulées", float(summary.decisions.get("ENTRY", 0)), c["min_entries"], at_least=True),
        _check("régimes représentés", float(regimes), c["min_regimes"], at_least=True),
        _check("spread observé / modélisé", ratio, c["max_spread_ratio"], at_least=False),
        _check(
            "décalage d'horloge p95 (ms)",
            summary.clock_skew_ms.get("p95"),
            c["max_clock_skew_p95_ms"],
            at_least=False,
        ),
        _check("session terminée", float(summary.ended), float(bool(c["require_ended"])), at_least=True),
    ]
    if summary.strategy not in spec["eligible_strategies"]:
        return "NOT_ELIGIBLE", results
    return ("PASS" if all(r.ok for r in results) else "FAIL"), results


def protocol_markdown(protocol_id: str, verdict: str, results: list[Criterion]) -> str:
    rows = [
        f"| {r.name} | {'N/A' if r.value is None else f'{r.value:.4g}'} | {r.threshold:g}"
        f" | {'OK' if r.ok else 'ÉCHEC'} |"
        for r in results
    ]
    note = {
        "NOT_ELIGIBLE": (
            "Stratégie non éligible (aucune porte de recherche passée) : qualification logicielle seulement."
        ),
        "PASS": "Tous les critères pré-enregistrés sont satisfaits.",
        "FAIL": "Au moins un critère pré-enregistré échoue : la promotion est bloquée.",
    }[verdict]
    return "\n".join(
        [
            f"## Protocole {protocol_id} : {verdict}",
            "",
            note,
            "",
            "| Critère | Valeur | Seuil | Résultat |",
            "|---|---|---|---|",
            *rows,
            "",
        ]
    )
