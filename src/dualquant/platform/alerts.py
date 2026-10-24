"""Alerts labeled by mode and by the order's confirmed status (spec §17, deliverable 31).

Every alert says whether it comes from a simulation (``RESEARCH`` … ``SHADOW``) or from a venue
(``TESTNET``, ``LIVE_CANARY``, ``LIVE``), keeps the decision intent apart from the status the venue
confirmed, and states that a reference price is not an execution price. The wording is checked:
"guaranteed", "certain", "risk-free" and their French forms are refused, and "executed" is allowed
only for a fill a venue confirmed (never in a simulation mode). Alerts are stored per tenant and
sent to the channels the plan allows; channel tokens are secrets and never printed.
"""

from __future__ import annotations

import re
import secrets
import threading
import time
import urllib.parse
import urllib.request
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum
from typing import Protocol

from dualquant.common.errors import SecurityError
from dualquant.live.modes import SIMULATION_MODES, ExecutionMode
from dualquant.live.orders import OrderState
from dualquant.platform.db import PlatformDB
from dualquant.platform.vault import SecretValue

FORBIDDEN = re.compile(
    r"\b(garanti[es]?|certaine?s?|sans risque|guaranteed?|certain(ly)?|risk[- ]free|sure profit)\b", re.I
)
EXECUTED = re.compile(r"\b(exécutée?s?|executed|rempli|filled)\b", re.I)
CONFIRMED_FILLS = frozenset({OrderState.FILLED, OrderState.PARTIALLY_FILLED})
MAX_PER_MINUTE = 30


class AlertKind(StrEnum):
    SIGNAL = "SIGNAL"  # a decision intent, not an order
    ORDER = "ORDER"  # an order whose venue-confirmed state is attached
    RISK = "RISK"
    DATA = "DATA"
    BILLING = "BILLING"
    CONNECTION = "CONNECTION"


class Severity(StrEnum):
    INFO = "INFO"
    WARNING = "WARNING"
    CRITICAL = "CRITICAL"


@dataclass(frozen=True, slots=True)
class Alert:
    tenant_id: str
    mode: ExecutionMode
    kind: AlertKind
    severity: Severity
    title: str
    at_ns: int
    account_id: str | None = None
    engine: str | None = None
    instrument: str | None = None
    order_state: OrderState | None = None  # as confirmed by the venue (or the simulator)
    reference_price: Decimal | None = None
    price_source: str | None = None
    reasons: tuple[str, ...] = ()
    experiment_id: str | None = None
    code_version: str | None = None
    details: dict[str, str] = field(default_factory=dict)

    @property
    def simulated(self) -> bool:
        return self.mode in SIMULATION_MODES


def check_wording(alert: Alert) -> None:
    """Refuse wording the spec forbids (§17): no promise, no false 'executed'."""
    text = " ".join([alert.title, *alert.reasons, *alert.details.values()])
    if FORBIDDEN.search(text):
        raise SecurityError("ALERT_WORDING", "alerts never promise an outcome")
    confirmed = alert.mode not in SIMULATION_MODES and alert.order_state in CONFIRMED_FILLS
    if EXECUTED.search(text) and not confirmed:
        raise SecurityError("ALERT_WORDING", "'executed' needs a fill the venue confirmed")
    if alert.kind is AlertKind.ORDER and alert.order_state is None:
        raise SecurityError("ALERT_ORDER_STATE", "an order alert carries the order's confirmed state")
    if alert.reference_price is not None and not alert.price_source:
        raise SecurityError("ALERT_PRICE_SOURCE", "a reference price needs its source")


def render(alert: Alert) -> str:
    """Plain text for a person. The first line always names the mode and whether it is real."""
    nature = "SIMULÉ" if alert.simulated else ("RÉEL" if alert.mode is not ExecutionMode.TESTNET else "DÉMO")
    head = f"[{alert.mode} · {nature}] {alert.severity} {alert.kind}: {alert.title}"
    lines = [head]
    if alert.engine or alert.instrument:
        lines.append(f"moteur {alert.engine or '-'} · instrument {alert.instrument or '-'}")
    if alert.kind is AlertKind.SIGNAL:
        lines.append("intention de décision : aucun ordre n'est envoyé par ce message")
    if alert.order_state is not None:
        who = "simulateur" if alert.simulated else "venue"
        lines.append(f"statut confirmé par la {who} : {alert.order_state}")
    if alert.reference_price is not None:
        lines.append(
            f"prix de référence {alert.reference_price} ({alert.price_source}) : pas forcément le prix"
            " d'exécution"
        )
    lines += [f"raison : {r}" for r in alert.reasons]
    lines += [f"{k} : {v}" for k, v in sorted(alert.details.items())]
    if alert.experiment_id or alert.code_version:
        lines.append(f"expérience {alert.experiment_id or '-'} · version {alert.code_version or '-'}")
    return "\n".join(lines)


class Channel(Protocol):
    name: str

    def send(self, text: str) -> None: ...


class TelegramChannel:
    """Bot API ``sendMessage``. The bot token is a :class:`SecretValue` and never appears in errors."""

    name = "TELEGRAM"

    def __init__(
        self,
        token: SecretValue,
        chat_id: str,
        *,
        post: Callable[[str, bytes], int] | None = None,
    ) -> None:
        self._token, self.chat_id = token, chat_id
        self._post = post or self._urllib_post

    @staticmethod
    def _urllib_post(url: str, body: bytes) -> int:
        req = urllib.request.Request(  # noqa: S310 (fixed https host)
            url, data=body, headers={"Content-Type": "application/x-www-form-urlencoded"}
        )
        with urllib.request.urlopen(req, timeout=10) as resp:  # noqa: S310 (fixed https host)
            return int(resp.status)

    def send(self, text: str) -> None:
        url = f"https://api.telegram.org/bot{self._token.reveal()}/sendMessage"
        body = urllib.parse.urlencode({"chat_id": self.chat_id, "text": text[:4000]}).encode()
        try:
            status = self._post(url, body)
        except Exception as exc:  # the URL holds the token: report the type only
            raise SecurityError("ALERT_CHANNEL", f"telegram send failed: {type(exc).__name__}") from None
        if status != 200:
            raise SecurityError("ALERT_CHANNEL", f"telegram answered HTTP {status}")


class AlertService:
    def __init__(self, db: PlatformDB, *, clock_ns: Callable[[], int] = time.time_ns) -> None:
        self.db, self._clock_ns = db, clock_ns
        self._channels: dict[str, list[Channel]] = {}
        self._recent: dict[str, deque[int]] = {}
        self._lock = threading.Lock()
        self.failures: list[str] = []

    def subscribe(self, tenant_id: str, channel: Channel, allowed: tuple[str, ...]) -> None:
        """Attach a channel for a tenant if its plan allows that channel type."""
        if channel.name not in allowed:
            raise SecurityError("ALERT_CHANNEL_PLAN", f"the plan does not include {channel.name} alerts")
        self._channels.setdefault(tenant_id, []).append(channel)

    def emit(self, alert: Alert) -> str:
        check_wording(alert)
        alert_id = f"al_{secrets.token_hex(8)}"
        text = render(alert)
        with self.db.tx() as c:
            c.execute(
                "INSERT INTO alerts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    alert_id,
                    alert.tenant_id,
                    alert.account_id,
                    alert.mode,
                    alert.severity,
                    alert.kind,
                    alert.order_state,
                    alert.title,
                    text,
                    alert.at_ns,
                ),
            )
        now = self._clock_ns()
        with self._lock:
            window = self._recent.setdefault(alert.tenant_id, deque())
            while window and now - window[0] > 60 * 10**9:
                window.popleft()
            throttled = len(window) >= MAX_PER_MINUTE and alert.severity is not Severity.CRITICAL
            if not throttled:
                window.append(now)
        if throttled:  # stored and visible on the dashboard, just not pushed
            return alert_id
        for ch in self._channels.get(alert.tenant_id, []):
            try:
                ch.send(text)
            except SecurityError as exc:
                self.failures.append(f"{alert.tenant_id}:{ch.name}:{exc.code}")
        return alert_id

    def recent(self, tenant_id: str, limit: int = 50) -> list[dict[str, object]]:
        rows = self.db.query(
            "SELECT alert_id, account_id, mode, severity, kind, order_state, title, body, at_ns FROM alerts"
            " WHERE tenant_id = ? ORDER BY at_ns DESC LIMIT ?",
            (tenant_id, limit),
        )
        return [dict(r) for r in rows]
