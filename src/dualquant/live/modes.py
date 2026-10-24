"""Execution modes and the audited promotion state machine (spec §0.3, §17.5).

LIVE is a state of an auditable machine, never a boolean. The rules:

- the five simulation modes (``RESEARCH`` .. ``SHADOW``) can never submit an order: the router
  refuses before any adapter is touched, and their environment is ``NONE``;
- ``TESTNET`` submits only to the venue's official test environment; ``LIVE_CANARY`` and ``LIVE``
  submit to production;
- ``LIVE_PAUSED`` and ``EMERGENCY_STOP`` keep the environment of the mode they came from and accept
  reduce-only orders only (the explicit policy for positions that stay open);
- every promotion needs a named operator, a reason and a gate: evidence files pinned by SHA-256,
  the certified code version, and for real money a hypothesis accepted by the registry and the
  explicit consent of the account holder. ``live_enabled`` is ``False`` by default, so a new
  version or a new account cannot reach production without an explicit configuration change;
- every transition is journaled. A restart never resumes trading: a session that was able to
  submit restarts in ``LIVE_PAUSED`` and needs an operator to resume.
"""

from __future__ import annotations

import hashlib
import threading
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, Protocol

from dualquant.common.errors import ConfigurationError, RiskError


class ExecutionMode(StrEnum):
    RESEARCH = "RESEARCH"
    SYNTHETIC_TEST = "SYNTHETIC_TEST"
    BACKTEST = "BACKTEST"
    PAPER = "PAPER"
    SHADOW = "SHADOW"
    TESTNET = "TESTNET"
    LIVE_CANARY = "LIVE_CANARY"
    LIVE = "LIVE"
    LIVE_PAUSED = "LIVE_PAUSED"
    EMERGENCY_STOP = "EMERGENCY_STOP"


class Environment(StrEnum):
    NONE = "NONE"
    TESTNET = "TESTNET"
    PRODUCTION = "PRODUCTION"


SIMULATION_MODES = frozenset(
    {
        ExecutionMode.RESEARCH,
        ExecutionMode.SYNTHETIC_TEST,
        ExecutionMode.BACKTEST,
        ExecutionMode.PAPER,
        ExecutionMode.SHADOW,
    }
)
SUBMITTING_MODES = frozenset({ExecutionMode.TESTNET, ExecutionMode.LIVE_CANARY, ExecutionMode.LIVE})
REDUCE_ONLY_MODES = frozenset({ExecutionMode.LIVE_PAUSED, ExecutionMode.EMERGENCY_STOP})

# evidence kinds required by spec §0.3 "Conditions minimales d'autorisation LIVE"
LIVE_EVIDENCE = (
    "CAUSAL_BACKTEST",
    "WALK_FORWARD",
    "OVERFITTING_ANALYSIS",
    "COST_SLIPPAGE_STRESS",
    "ACCOUNTING_RECONCILIATION",
    "PAPER_SHADOW",
    "INCIDENT_KILL_SWITCH",
    "TENANT_ISOLATION",
    "SECRETS_PROTECTION",
    "TESTNET_EXECUTION",
)
GATE_EVIDENCE: dict[ExecutionMode, tuple[str, ...]] = {
    ExecutionMode.TESTNET: ("SOFTWARE_TESTS",),
    ExecutionMode.LIVE_CANARY: ("SOFTWARE_TESTS", *LIVE_EVIDENCE),
    ExecutionMode.LIVE: ("SOFTWARE_TESTS", *LIVE_EVIDENCE, "LIVE_CANARY_REPORT"),
}
ACCEPTED_STATUS = "ACCEPTED_FOR_NEXT_PHASE"  # registry verdict a strategy needs for real money


def may_submit(mode: ExecutionMode, *, reduces_exposure: bool) -> bool:
    """Whether a mode lets an order reach a venue adapter at all."""
    if mode in SUBMITTING_MODES:
        return True
    return reduces_exposure and mode in REDUCE_ONLY_MODES


@dataclass(frozen=True, slots=True)
class Evidence:
    kind: str
    path: str
    sha256: str  # pinned when the evidence was reviewed; re-checked at every promotion


@dataclass(frozen=True, slots=True)
class GateEvidence:
    """What an operator presents to promote a session."""

    code_version: str  # the version the evidence covers; must equal the running version
    evidence: tuple[Evidence, ...] = ()
    hypothesis_id: str | None = None
    account_consent_ns: int | None = None  # explicit consent of the account holder (real money)


@dataclass(frozen=True, slots=True)
class Transition:
    from_mode: ExecutionMode
    to_mode: ExecutionMode
    environment: Environment
    operator: str
    reason: str
    at_ns: int
    detail: dict[str, str] = field(default_factory=dict)


class Recorder(Protocol):
    def append(self, kind: str, body: dict[str, Any]) -> dict[str, Any]: ...


@dataclass(frozen=True, slots=True)
class LivePolicy:
    """Protected promotion settings (not writable by strategies)."""

    code_version: str
    live_enabled: bool = False  # production stays unreachable unless explicitly enabled
    hypotheses: Mapping[str, str] = field(default_factory=dict)  # hypothesis_id -> registry status
    max_consent_age_ns: int = 30 * 86_400 * 10**9


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class ModeController:
    """Thread-safe mode state. Only ``transition`` changes it, and every change is journaled."""

    def __init__(self, policy: LivePolicy, recorder: Recorder, root: Path) -> None:
        if not policy.code_version.strip():
            raise ConfigurationError("LIVE_NO_VERSION", "the running code version must be known")
        self.policy, self._recorder, self._root = policy, recorder, root
        self._lock = threading.Lock()
        self._mode = ExecutionMode.SHADOW
        self._environment = Environment.NONE
        self._resume_to: ExecutionMode | None = None
        self.history: list[Transition] = []

    @property
    def mode(self) -> ExecutionMode:
        with self._lock:
            return self._mode

    @property
    def environment(self) -> Environment:
        with self._lock:
            return self._environment

    def state(self) -> tuple[ExecutionMode, Environment]:
        with self._lock:
            return self._mode, self._environment

    def restore(self, last_mode: ExecutionMode, last_environment: Environment, at_ns: int) -> None:
        """After a restart: never resume submitting; a venue session restarts paused."""
        with self._lock:
            if last_environment is Environment.NONE or last_mode in SIMULATION_MODES:
                target, env = ExecutionMode.SHADOW, Environment.NONE
            else:
                target, env = ExecutionMode.LIVE_PAUSED, last_environment
            self._resume_to = None
            self._apply(
                target,
                env,
                operator="system",
                reason=f"restart after {last_mode}/{last_environment}",
                at_ns=at_ns,
                detail={},
            )

    def emergency_stop(self, reason: str, at_ns: int, operator: str = "system") -> None:
        """Always allowed from a venue session (a watchdog may call it); idempotent."""
        with self._lock:
            if self._environment is Environment.NONE or self._mode is ExecutionMode.EMERGENCY_STOP:
                return
            if self._mode in SUBMITTING_MODES:
                self._resume_to = self._mode
            self._apply(
                ExecutionMode.EMERGENCY_STOP,
                self._environment,
                operator=operator,
                reason=reason,
                at_ns=at_ns,
                detail={},
            )

    def transition(  # noqa: PLR0912 (one branch per rule of the state machine)
        self,
        target: ExecutionMode,
        operator: str,
        reason: str,
        at_ns: int,
        *,
        gate: GateEvidence | None = None,
        venue_flat: bool = False,
        reconciled: bool = False,
    ) -> Transition:
        if not operator.strip() or not reason.strip():
            raise RiskError("MODE_NO_OPERATOR", "a mode change needs a named operator and a reason")
        with self._lock:
            current, env = self._mode, self._environment
            if target is current:
                raise RiskError("MODE_UNCHANGED", f"already in {current}")
            detail: dict[str, str] = {}
            new_env: Environment
            if target is ExecutionMode.EMERGENCY_STOP:
                if env is Environment.NONE:
                    raise RiskError("MODE_TRANSITION_REFUSED", "no venue session to stop")
                if current in SUBMITTING_MODES:
                    self._resume_to = current
                new_env = env
            elif target is ExecutionMode.LIVE_PAUSED:
                if current in SUBMITTING_MODES:
                    self._resume_to = current
                elif current is ExecutionMode.EMERGENCY_STOP:
                    if not reconciled:
                        raise RiskError(
                            "MODE_NOT_RECONCILED", "leave EMERGENCY_STOP only after a clean reconciliation"
                        )
                else:
                    raise RiskError("MODE_TRANSITION_REFUSED", f"{current} -> {target}")
                new_env = env
            elif target in SIMULATION_MODES:
                if env is not Environment.NONE and current is not ExecutionMode.LIVE_PAUSED:
                    raise RiskError("MODE_TRANSITION_REFUSED", "pause a venue session before leaving it")
                if env is not Environment.NONE and not (venue_flat and reconciled):
                    raise RiskError(
                        "MODE_VENUE_NOT_FLAT",
                        "leaving a venue needs a reconciled, flat account: stopping does not close positions",
                    )
                self._resume_to = None
                new_env = Environment.NONE
            else:  # TESTNET, LIVE_CANARY, LIVE
                new_env = Environment.TESTNET if target is ExecutionMode.TESTNET else Environment.PRODUCTION
                resuming = current is ExecutionMode.LIVE_PAUSED and self._resume_to is target
                allowed_from = {
                    ExecutionMode.TESTNET: SIMULATION_MODES,
                    ExecutionMode.LIVE_CANARY: frozenset({ExecutionMode.TESTNET}),
                    ExecutionMode.LIVE: frozenset({ExecutionMode.LIVE_CANARY}),
                }[target]
                if not resuming and current not in allowed_from:
                    raise RiskError("MODE_TRANSITION_REFUSED", f"{current} -> {target}")
                if resuming and not reconciled:
                    raise RiskError("MODE_NOT_RECONCILED", "resume only after a clean reconciliation")
                if env not in (Environment.NONE, new_env) and not (venue_flat and reconciled):
                    raise RiskError(
                        "MODE_VENUE_NOT_FLAT", f"leave {env} reconciled and flat before entering {new_env}"
                    )
                detail = self._check_gate(target, gate, at_ns)
                self._resume_to = None
            return self._apply(target, new_env, operator=operator, reason=reason, at_ns=at_ns, detail=detail)

    def _check_gate(self, target: ExecutionMode, gate: GateEvidence | None, at_ns: int) -> dict[str, str]:
        if gate is None:
            raise RiskError("GATE_MISSING", f"{target} needs gate evidence")
        if gate.code_version != self.policy.code_version:
            raise RiskError(
                "GATE_VERSION",
                f"evidence covers {gate.code_version!r}, running {self.policy.code_version!r}",
            )
        if target is not ExecutionMode.TESTNET:
            if not self.policy.live_enabled:
                raise RiskError("LIVE_DISABLED", "production is disabled by configuration")
            hyp = gate.hypothesis_id
            status = self.policy.hypotheses.get(hyp) if hyp else None
            if status != ACCEPTED_STATUS:
                raise RiskError("GATE_HYPOTHESIS", f"{hyp!r} has status {status!r}, needs {ACCEPTED_STATUS}")
            consent = gate.account_consent_ns
            if consent is None or not 0 <= at_ns - consent <= self.policy.max_consent_age_ns:
                raise RiskError("GATE_CONSENT", "no recent explicit consent of the account holder")
        by_kind = {e.kind: e for e in gate.evidence}
        missing = [k for k in GATE_EVIDENCE[target] if k not in by_kind]
        if missing:
            raise RiskError("GATE_EVIDENCE_MISSING", ", ".join(missing))
        detail: dict[str, str] = {"code_version": gate.code_version}
        for kind in GATE_EVIDENCE[target]:
            ev = by_kind[kind]
            path = (self._root / ev.path).resolve()
            if not path.is_relative_to(self._root.resolve()) or not path.is_file():
                raise RiskError("GATE_EVIDENCE_MISSING", f"{kind}: {ev.path} not found under the root")
            digest = _sha256(path)
            if digest != ev.sha256:
                raise RiskError("GATE_EVIDENCE_CHANGED", f"{kind}: {ev.path} changed since review")
            detail[kind] = f"{ev.path}@{digest[:16]}"
        if gate.hypothesis_id:
            detail["hypothesis_id"] = gate.hypothesis_id
        return detail

    def _apply(
        self,
        target: ExecutionMode,
        env: Environment,
        *,
        operator: str,
        reason: str,
        at_ns: int,
        detail: dict[str, str],
    ) -> Transition:
        tr = Transition(self._mode, target, env, operator, reason, at_ns, detail)
        # journal first: a transition that cannot be recorded does not happen
        self._recorder.append("MODE_TRANSITION", asdict(tr))
        self._mode, self._environment = target, env
        self.history.append(tr)
        return tr
