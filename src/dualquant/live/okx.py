"""OKX v5 REST execution adapter (spec §17.5), TESTNET = OKX Demo Trading.

Facts used (OKX API v5 documentation, read 2026-10-24):

- REST host ``https://openapi.okx.com`` for production and demo; demo requests carry the header
  ``x-simulated-trading: 1`` and need a Demo Trading API key (a key of the other environment is
  refused with 50101). The adapter sets the header from its environment and nothing else.
- Private requests: ``OK-ACCESS-KEY``, ``OK-ACCESS-PASSPHRASE``, ``OK-ACCESS-TIMESTAMP`` (ISO-8601 UTC,
  milliseconds, within 30 s of server time) and ``OK-ACCESS-SIGN`` = Base64(HMAC-SHA256(secret,
  timestamp + METHOD + requestPath[+query] + body)).
- ``expTime`` header on place order: the server does not process the request after that time.
  This bounds an unknown outcome: once ``expTime`` has passed, an order the venue does not know
  was never placed.
- ``clOrdId``: 1-32 alphanumerics, unique only among pending orders (the router never reuses one).
- Error codes: 50011 rate limit, 50013 systems busy, 50001 service unavailable, 50004 endpoint
  timeout "does not mean that the request was successful or failed", 50026 system error, 501xx
  authentication, 51016 client order id already exists, 51603 order does not exist.
- Order states: ``live``, ``partially_filled``, ``filled``, ``canceled``, ``mmp_canceled``; ``fee`` is
  negative when charged, positive for a rebate.

Rate limits are enforced locally before anything is sent (the documented per-endpoint limits);
a locally limited request raises ``RATE_LIMITED`` and has not left the process.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from dualquant.common.errors import ConfigurationError
from dualquant.common.events import Side
from dualquant.live.modes import Environment
from dualquant.live.orders import OrderState
from dualquant.live.venue import (
    Ack,
    InstrumentRules,
    OrderRequest,
    OrderStatus,
    Position,
    VenueError,
    VenueErrorKind,
)

BASE_URL = "https://openapi.okx.com"
VENUE = "OKX"
USER_AGENT = "dualquant-live/1.0"

# (status, body) from a transport; an exception means no response was received
Transport = Callable[[str, str, dict[str, str], bytes | None, float], tuple[int, bytes]]

STATES = {
    "live": OrderState.ACKNOWLEDGED,
    "partially_filled": OrderState.PARTIALLY_FILLED,
    "filled": OrderState.FILLED,
    "canceled": OrderState.CANCELED,
    "mmp_canceled": OrderState.CANCELED,
}
ORDER_TYPES = frozenset({"limit", "post_only", "ioc", "fok", "market"})
RATE_LIMITED = frozenset({"50011", "50013", "50061"})
UNAVAILABLE = frozenset({"50001", "50004", "50026"})
NOT_FOUND = "51603"
DUPLICATE_CLIENT_ID = "51016"
# documented limits (requests, window seconds) per endpoint
LIMITS: dict[str, tuple[int, float]] = {
    "/api/v5/trade/order": (60, 2.0),
    "/api/v5/trade/cancel-order": (60, 2.0),
    "/api/v5/trade/orders-pending": (60, 2.0),
    "/api/v5/account/positions": (10, 2.0),
    "/api/v5/account/balance": (10, 2.0),
    "/api/v5/public/instruments": (20, 2.0),
    "/api/v5/public/time": (10, 2.0),
    "/api/v5/account/config": (5, 2.0),
    "/api/v5/account/set-position-mode": (5, 2.0),
    "/api/v5/trade/order-algo": (20, 2.0),
    "/api/v5/trade/orders-algo-pending": (20, 2.0),
    "/api/v5/trade/cancel-algos": (20, 2.0),
}


def urllib_transport(
    method: str, url: str, headers: dict[str, str], body: bytes | None, timeout_s: float
) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=body, headers=headers, method=method)  # noqa: S310 (fixed https host)
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:  # noqa: S310
            return int(resp.status), resp.read()
    except urllib.error.HTTPError as exc:  # a response with an error status is still a response
        return int(exc.code), exc.read()


@dataclass(frozen=True, slots=True)
class OkxCredentials:
    api_key: str = field(repr=False)
    secret: str = field(repr=False)
    passphrase: str = field(repr=False)

    @classmethod
    def from_env(cls, environment: Environment) -> OkxCredentials:
        """Demo keys from ``OKX_DEMO_*``; production keys from ``OKX_LIVE_*``, never under CI or tests."""
        if environment is Environment.PRODUCTION:
            if os.environ.get("CI") or os.environ.get("PYTEST_CURRENT_TEST"):
                raise ConfigurationError(
                    "LIVE_KEYS_FORBIDDEN", "production keys are forbidden in CI and tests"
                )
            prefix = "OKX_LIVE_"
        elif environment is Environment.TESTNET:
            prefix = "OKX_DEMO_"
        else:
            raise ConfigurationError("LIVE_NO_ENVIRONMENT", "simulation modes have no venue credentials")
        names = ("API_KEY", "SECRET", "PASSPHRASE")
        values = [os.environ.get(prefix + n, "") for n in names]
        missing = [prefix + n for n, v in zip(names, values, strict=True) if not v]
        if missing:
            raise ConfigurationError("LIVE_KEYS_MISSING", ", ".join(missing))
        return cls(*values)


def sign(secret: str, timestamp: str, method: str, path: str, body: str) -> str:
    mac = hmac.new(secret.encode(), (timestamp + method + path + body).encode(), hashlib.sha256)
    return base64.b64encode(mac.digest()).decode()


def iso_ms(ns: int) -> str:
    dt = datetime.fromtimestamp(ns // 1_000_000 / 1000, tz=UTC)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{(ns // 1_000_000) % 1000:03d}Z"


def _dec(value: Any, name: str) -> Decimal:
    try:
        out = Decimal(str(value))
    except InvalidOperation as exc:
        raise VenueError(VenueErrorKind.TRANSIENT, "PARSE", f"{name}={value!r}") from exc
    if not out.is_finite():
        raise VenueError(VenueErrorKind.TRANSIENT, "PARSE", f"{name}={value!r}")
    return out


def inst_type(instrument_id: str) -> str:
    return "SWAP" if instrument_id.endswith("-SWAP") else "SPOT"


class OkxExecution:
    venue = VENUE

    def __init__(
        self,
        environment: Environment,
        credentials: OkxCredentials,
        *,
        transport: Transport = urllib_transport,
        clock_ns: Callable[[], int] = time.time_ns,
        timeout_s: float = 5.0,
    ) -> None:
        if environment is Environment.NONE:
            raise ConfigurationError("LIVE_NO_ENVIRONMENT", "an execution adapter needs a venue environment")
        self.environment = environment
        self._creds, self._transport, self._clock_ns, self._timeout_s = (
            credentials,
            transport,
            clock_ns,
            timeout_s,
        )
        self._offset_ns = 0
        self._lock = threading.Lock()
        self._calls: dict[str, deque[float]] = {}
        self._rules: dict[str, InstrumentRules] = {}

    # transport ---------------------------------------------------------------------------------

    def _throttle(self, path: str) -> None:
        count, window = LIMITS.get(path, (10, 2.0))
        now = self._clock_ns() / 1e9
        with self._lock:
            calls = self._calls.setdefault(path, deque())
            while calls and now - calls[0] >= window:
                calls.popleft()
            if len(calls) >= count:
                raise VenueError(VenueErrorKind.RATE_LIMITED, "LOCAL", f"{path}: {count} per {window} s")
            calls.append(now)

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, str] | None = None,
        body: dict[str, Any] | list[dict[str, Any]] | None = None,
        private: bool = True,
        mutating: bool = False,
        headers: dict[str, str] | None = None,
    ) -> list[dict[str, Any]]:
        self._throttle(path)
        query = "?" + urllib.parse.urlencode(params) if params else ""
        raw = "" if body is None else json.dumps(body, separators=(",", ":"))
        hdrs = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            # the CDN in front of OKX answers 403 to urllib's default user agent (observed 2026-10-24)
            "User-Agent": USER_AGENT,
            **(headers or {}),
        }
        if self.environment is Environment.TESTNET:
            hdrs["x-simulated-trading"] = "1"
        if private:
            ts = iso_ms(self._clock_ns() + self._offset_ns)
            hdrs |= {
                "OK-ACCESS-KEY": self._creds.api_key,
                "OK-ACCESS-PASSPHRASE": self._creds.passphrase,
                "OK-ACCESS-TIMESTAMP": ts,
                "OK-ACCESS-SIGN": sign(self._creds.secret, ts, method, path + query, raw),
            }
        lost = VenueErrorKind.UNKNOWN_OUTCOME if mutating else VenueErrorKind.TRANSIENT
        try:
            status, payload = self._transport(
                method,
                BASE_URL + path + query,
                hdrs,
                raw.encode() if body is not None else None,
                self._timeout_s,
            )
        except (TimeoutError, ConnectionError, urllib.error.URLError, OSError) as exc:
            raise VenueError(lost, "NO_RESPONSE", f"{method} {path}: {type(exc).__name__}") from exc
        if status == 401:
            raise VenueError(VenueErrorKind.AUTH, "HTTP401", f"{method} {path}: {payload[:200]!r}")
        if status == 429:
            raise VenueError(VenueErrorKind.RATE_LIMITED, "HTTP429", f"{method} {path}")
        try:
            doc = json.loads(payload)
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise VenueError(lost, f"HTTP{status}", f"{method} {path}: unreadable response") from exc
        if not isinstance(doc, dict):
            raise VenueError(lost, f"HTTP{status}", f"{method} {path}: unexpected response")
        code = str(doc.get("code", ""))
        data = doc.get("data") or []
        if not isinstance(data, list):
            raise VenueError(lost, f"HTTP{status}", f"{method} {path}: data is not a list")
        if code == "0" and status < 400:
            return [d for d in data if isinstance(d, dict)]
        # batch-style endpoints report the per-item code in data[0].sCode
        if code in ("1", "2") and data and isinstance(data[0], dict):
            code = str(data[0].get("sCode", code))
            msg = str(data[0].get("sMsg", ""))
        else:
            msg = str(doc.get("msg", ""))
        raise self._classify(code, msg, status, mutating=mutating)

    @staticmethod
    def _classify(code: str, msg: str, status: int, *, mutating: bool) -> VenueError:
        lost = VenueErrorKind.UNKNOWN_OUTCOME if mutating else VenueErrorKind.TRANSIENT
        if code in RATE_LIMITED:
            return VenueError(VenueErrorKind.RATE_LIMITED, code, msg)
        if code in UNAVAILABLE or status >= 500:
            return VenueError(lost, code or f"HTTP{status}", msg)
        if code.startswith("501"):
            return VenueError(VenueErrorKind.AUTH, code, msg)
        if code == NOT_FOUND:
            return VenueError(VenueErrorKind.NOT_FOUND, code, msg)
        if code == DUPLICATE_CLIENT_ID:
            # ids are never reused, so an earlier attempt of this very order reached the venue
            return VenueError(VenueErrorKind.UNKNOWN_OUTCOME, code, msg)
        return VenueError(VenueErrorKind.REJECTED, code or f"HTTP{status}", msg)

    # adapter -----------------------------------------------------------------------------------

    def server_time_ns(self) -> int:
        sent = self._clock_ns()
        data = self._request("GET", "/api/v5/public/time", private=False)
        received = self._clock_ns()
        server = int(_dec(data[0]["ts"], "ts")) * 1_000_000 if data else 0
        if server <= 0:
            raise VenueError(VenueErrorKind.TRANSIENT, "PARSE", "no server time")
        self._offset_ns = server - (sent + received) // 2
        return server

    @property
    def clock_offset_ns(self) -> int:
        return self._offset_ns

    def instrument_rules(self, instrument_id: str) -> InstrumentRules:
        cached = self._rules.get(instrument_id)
        if cached is not None:
            return cached
        data = self._request(
            "GET",
            "/api/v5/public/instruments",
            params={"instType": inst_type(instrument_id), "instId": instrument_id},
            private=False,
        )
        if len(data) != 1 or data[0].get("instId") != instrument_id:
            raise VenueError(VenueErrorKind.REJECTED, "INSTRUMENT", f"{instrument_id} not listed")
        d = data[0]
        rules = InstrumentRules(
            instrument_id=instrument_id,
            tick_size=_dec(d["tickSz"], "tickSz"),
            lot_size=_dec(d["lotSz"], "lotSz"),
            min_size=_dec(d["minSz"], "minSz"),
            max_limit_size=_dec(d["maxLmtSz"], "maxLmtSz") if d.get("maxLmtSz") else Decimal("1e18"),
            contract_value=_dec(d["ctVal"], "ctVal") if d.get("ctVal") else Decimal(1),
            tradable=d.get("state") == "live",
        )
        self._rules[instrument_id] = rules
        return rules

    def place(self, request: OrderRequest) -> Ack:
        if request.order_type not in ORDER_TYPES:
            raise VenueError(VenueErrorKind.REJECTED, "LOCAL", f"order type {request.order_type}")
        body: dict[str, Any] = {
            "instId": request.instrument_id,
            "tdMode": request.trade_mode,
            "side": "buy" if request.side is Side.BUY else "sell",
            "ordType": request.order_type,
            "sz": format(request.size, "f"),
            "clOrdId": request.client_order_id,
        }
        if request.order_type != "market":
            if request.price is None:
                raise VenueError(VenueErrorKind.REJECTED, "LOCAL", "limit order without a price")
            body["px"] = format(request.price, "f")
        if request.reduce_only:
            body["reduceOnly"] = True
        exp_ms = (request.expires_ns + self._offset_ns) // 1_000_000
        data = self._request(
            "POST", "/api/v5/trade/order", body=body, mutating=True, headers={"expTime": str(exp_ms)}
        )
        if not data or data[0].get("clOrdId") != request.client_order_id or not data[0].get("ordId"):
            raise VenueError(VenueErrorKind.UNKNOWN_OUTCOME, "ACK", "acknowledgement without the order ids")
        ts = data[0].get("ts")
        at = int(_dec(ts, "ts")) * 1_000_000 if ts else self._clock_ns()
        return Ack(request.client_order_id, str(data[0]["ordId"]), at)

    def _status(self, d: dict[str, Any]) -> OrderStatus:
        venue_state = str(d.get("state", ""))
        state = STATES.get(venue_state)
        if state is None:
            raise VenueError(VenueErrorKind.UNKNOWN_OUTCOME, "STATE", f"unknown order state {venue_state!r}")
        avg = d.get("avgPx")
        fee = d.get("fee") or "0"
        return OrderStatus(
            client_order_id=str(d.get("clOrdId", "")),
            venue_order_id=str(d.get("ordId", "")),
            instrument_id=str(d.get("instId", "")),
            state=state,
            size=_dec(d["sz"], "sz"),
            filled_size=_dec(d.get("accFillSz") or "0", "accFillSz"),
            avg_price=_dec(avg, "avgPx") if avg else None,
            fee=-_dec(fee, "fee"),
            fee_currency=str(d.get("feeCcy", "")),
            updated_ns=int(_dec(d.get("uTime") or "0", "uTime")) * 1_000_000,
            venue_state=venue_state,
        )

    def get_order(self, instrument_id: str, client_order_id: str) -> OrderStatus:
        data = self._request(
            "GET", "/api/v5/trade/order", params={"instId": instrument_id, "clOrdId": client_order_id}
        )
        if not data:
            raise VenueError(VenueErrorKind.NOT_FOUND, NOT_FOUND, f"{client_order_id} not returned")
        status = self._status(data[0])
        if status.client_order_id != client_order_id:
            raise VenueError(VenueErrorKind.TRANSIENT, "MISMATCH", f"asked {client_order_id}, got {status}")
        return status

    def cancel(self, instrument_id: str, client_order_id: str) -> None:
        self._request(
            "POST",
            "/api/v5/trade/cancel-order",
            body={"instId": instrument_id, "clOrdId": client_order_id},
            mutating=True,
        )

    def open_orders(self) -> list[OrderStatus]:
        out: list[OrderStatus] = []
        after: str | None = None
        for _ in range(100):  # 100 pages of 100: the venue caps pending orders at 4,000
            params = {"limit": "100"} | ({"after": after} if after else {})
            data = self._request("GET", "/api/v5/trade/orders-pending", params=params)
            out.extend(self._status(d) for d in data)
            if len(data) < 100:
                return out
            after = str(data[-1]["ordId"])
        raise VenueError(VenueErrorKind.TRANSIENT, "PAGES", "pending orders did not end")

    def positions(self) -> list[Position]:
        """Derivative positions in net mode (spot holdings are balances, not positions)."""
        data = self._request("GET", "/api/v5/account/positions")
        out = []
        for d in data:
            if d.get("posSide") not in (None, "", "net"):
                raise VenueError(
                    VenueErrorKind.REJECTED, "POS_MODE", "long/short position mode is not supported"
                )
            size = _dec(d.get("pos") or "0", "pos")
            if size == 0:
                continue
            avg = d.get("avgPx")
            out.append(Position(str(d["instId"]), size, _dec(avg, "avgPx") if avg else None))
        return out

    def account_config(self) -> dict[str, str]:
        """Key and account facts (``perm``, ``ip``, ``uid``, ``acctLv``, ``posMode``) from a read endpoint."""
        data = self._request("GET", "/api/v5/account/config")
        if not data:
            raise VenueError(VenueErrorKind.TRANSIENT, "PARSE", "empty account config")
        keys = ("uid", "mainUid", "perm", "ip", "acctLv", "posMode", "label")
        return {k: str(data[0].get(k, "")) for k in keys}

    def place_position_stop(
        self,
        instrument_id: str,
        close_side: Side,
        trigger_price: Decimal,
        client_algo_id: str,
        trade_mode: str,
    ) -> str:
        """Protective stop for the WHOLE net position: a mark-price trigger closing it at market.

        ``closeFraction=1`` with ``reduceOnly`` and ``cxlOnClosePos``: OKX keeps one such order per
        position, sizes it to the position when it fires, and cancels it once the position is fully
        closed by any other order. Returns the venue's algo id.
        """
        body = {
            "instId": instrument_id,
            "tdMode": trade_mode,
            "side": "buy" if close_side is Side.BUY else "sell",
            "ordType": "conditional",
            "closeFraction": "1",
            "reduceOnly": True,
            "cxlOnClosePos": True,
            "slTriggerPx": format(trigger_price, "f"),
            "slOrdPx": "-1",
            "slTriggerPxType": "mark",
            "algoClOrdId": client_algo_id,
        }
        data = self._request("POST", "/api/v5/trade/order-algo", body=body, mutating=True)
        if not data or not data[0].get("algoId") or data[0].get("sCode", "0") != "0":
            raise VenueError(VenueErrorKind.UNKNOWN_OUTCOME, "ALGO_ACK", f"stop not acknowledged: {data}")
        return str(data[0]["algoId"])

    def pending_stops(self, instrument_id: str) -> list[dict[str, str]]:
        """Pending conditional (stop) orders of one instrument: algo id, trigger, side."""
        data = self._request(
            "GET",
            "/api/v5/trade/orders-algo-pending",
            params={"ordType": "conditional", "instId": instrument_id},
        )
        return [
            {
                "algo_id": str(d.get("algoId", "")),
                "client_algo_id": str(d.get("algoClOrdId", "")),
                "side": str(d.get("side", "")),
                "trigger": str(d.get("slTriggerPx", "")),
            }
            for d in data
        ]

    def cancel_stops(self, instrument_id: str, algo_ids: list[str]) -> None:
        if not algo_ids:
            return
        body = [{"instId": instrument_id, "algoId": a} for a in algo_ids]
        self._request("POST", "/api/v5/trade/cancel-algos", body=body, mutating=True)

    def set_net_mode(self) -> None:
        """Switch the account to net position mode, the only one this adapter trades.

        In long/short mode every derivative order needs ``posSide`` (OKX error 51000). OKX accepts
        the switch only with no open position or pending order; the caller checks that first.
        """
        data = self._request(
            "POST", "/api/v5/account/set-position-mode", body={"posMode": "net_mode"}, mutating=True
        )
        if not data or data[0].get("posMode") != "net_mode":
            raise VenueError(VenueErrorKind.UNKNOWN_OUTCOME, "POS_MODE", "switch not acknowledged")

    def total_equity_usd(self) -> Decimal:
        """Account equity in USD as the venue reports it (``totalEq``)."""
        data = self._request("GET", "/api/v5/account/balance")
        if not data or not data[0].get("totalEq"):
            raise VenueError(VenueErrorKind.TRANSIENT, "PARSE", "no totalEq in balance")
        return _dec(data[0]["totalEq"], "totalEq")
