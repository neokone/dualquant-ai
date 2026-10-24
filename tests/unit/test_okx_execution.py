from __future__ import annotations

import base64
import hashlib
import hmac
import json
from decimal import Decimal
from typing import Any

import pytest

from dualquant.common.errors import ConfigurationError
from dualquant.common.events import Side
from dualquant.live.modes import Environment
from dualquant.live.okx import BASE_URL, OkxCredentials, OkxExecution, iso_ms, sign
from dualquant.live.orders import OrderState
from dualquant.live.venue import OrderRequest, VenueError, VenueErrorKind

NOW = 1_800_000_000_123_000_000
CREDS = OkxCredentials("key-1", "c2VjcmV0", "pass-1")


class Wire:
    """Records requests and answers from a queue of (status, body) or exceptions."""

    def __init__(self, *answers: Any) -> None:
        self.answers = list(answers)
        self.sent: list[tuple[str, str, dict[str, str], bytes | None]] = []

    def __call__(
        self, method: str, url: str, headers: dict[str, str], body: bytes | None, timeout_s: float
    ) -> tuple[int, bytes]:
        self.sent.append((method, url, headers, body))
        answer = self.answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        status, doc = answer
        return status, json.dumps(doc).encode() if not isinstance(doc, bytes) else doc


def okx(wire: Wire, env: Environment = Environment.TESTNET) -> OkxExecution:
    return OkxExecution(env, CREDS, transport=wire, clock_ns=lambda: NOW)


def request(**kw: Any) -> OrderRequest:
    base: dict[str, Any] = {
        "client_order_id": "dqabc1",
        "instrument_id": "BTC-USDT-SWAP",
        "side": Side.BUY,
        "size": Decimal("0.01"),
        "price": Decimal("60000.1"),
        "order_type": "post_only",
        "reduce_only": False,
        "trade_mode": "cross",
        "expires_ns": NOW + 5_000_000_000,
    }
    return OrderRequest(**(base | kw))


ACK = (
    200,
    {
        "code": "0",
        "msg": "",
        "data": [{"clOrdId": "dqabc1", "ordId": "123", "sCode": "0", "ts": "1800000000200"}],
    },
)


def test_place_signs_and_marks_demo_requests() -> None:
    wire = Wire(ACK)
    ack = okx(wire).place(request())
    assert ack.venue_order_id == "123" and ack.at_ns == 1_800_000_000_200_000_000
    method, url, headers, body = wire.sent[0]
    assert method == "POST" and url == BASE_URL + "/api/v5/trade/order"
    assert headers["x-simulated-trading"] == "1"
    assert headers["expTime"] == str((NOW + 5_000_000_000) // 1_000_000)
    assert headers["OK-ACCESS-TIMESTAMP"] == "2027-01-15T08:00:00.123Z" == iso_ms(NOW)
    assert body is not None
    doc = json.loads(body)
    assert doc == {
        "instId": "BTC-USDT-SWAP",
        "tdMode": "cross",
        "side": "buy",
        "ordType": "post_only",
        "sz": "0.01",
        "px": "60000.1",
        "clOrdId": "dqabc1",
    }
    prehash = headers["OK-ACCESS-TIMESTAMP"] + "POST" + "/api/v5/trade/order" + body.decode()
    expected = base64.b64encode(hmac.new(b"c2VjcmV0", prehash.encode(), hashlib.sha256).digest()).decode()
    assert headers["OK-ACCESS-SIGN"] == expected
    assert (
        sign("c2VjcmV0", headers["OK-ACCESS-TIMESTAMP"], "POST", "/api/v5/trade/order", body.decode())
        == expected
    )


def test_production_requests_never_carry_the_demo_header() -> None:
    wire = Wire(ACK)
    okx(wire, Environment.PRODUCTION).place(request())
    assert "x-simulated-trading" not in wire.sent[0][2]
    with pytest.raises(ConfigurationError, match="LIVE_NO_ENVIRONMENT"):
        OkxExecution(Environment.NONE, CREDS, transport=wire)


def test_get_query_is_part_of_the_signature() -> None:
    row = {
        "clOrdId": "dqabc1",
        "ordId": "1",
        "instId": "BTC-USDT-SWAP",
        "state": "partially_filled",
        "sz": "0.05",
        "accFillSz": "0.02",
        "avgPx": "60000",
        "fee": "-0.0006",
        "feeCcy": "USDT",
        "uTime": "1800000000300",
    }
    wire = Wire((200, {"code": "0", "data": [row]}))
    st = okx(wire).get_order("BTC-USDT-SWAP", "dqabc1")
    assert st.state is OrderState.PARTIALLY_FILLED and st.filled_size == Decimal("0.02")
    assert st.fee == Decimal("0.0006")  # OKX reports a charged fee as negative
    _, url, headers, body = wire.sent[0]
    path = url.removeprefix(BASE_URL)
    assert path == "/api/v5/trade/order?instId=BTC-USDT-SWAP&clOrdId=dqabc1" and body is None
    assert headers["OK-ACCESS-SIGN"] == sign("c2VjcmV0", headers["OK-ACCESS-TIMESTAMP"], "GET", path, "")


@pytest.mark.parametrize(
    ("answer", "kind_post", "kind_get"),
    [
        ((200, {"code": "50004", "msg": "timeout", "data": []}), "UNKNOWN_OUTCOME", "TRANSIENT"),
        ((503, {"code": "50001", "msg": "unavailable", "data": []}), "UNKNOWN_OUTCOME", "TRANSIENT"),
        ((502, b"<html>bad gateway</html>"), "UNKNOWN_OUTCOME", "TRANSIENT"),
        (TimeoutError("read timed out"), "UNKNOWN_OUTCOME", "TRANSIENT"),
        (ConnectionResetError("reset"), "UNKNOWN_OUTCOME", "TRANSIENT"),
        ((200, {"code": "50011", "msg": "rate", "data": []}), "RATE_LIMITED", "RATE_LIMITED"),
        ((429, {"code": "50013", "msg": "busy", "data": []}), "RATE_LIMITED", "RATE_LIMITED"),
        ((401, {"code": "50113", "msg": "Invalid signature", "data": []}), "AUTH", "AUTH"),
        ((200, {"code": "50101", "msg": "env", "data": []}), "AUTH", "AUTH"),
        ((200, {"code": "51603", "msg": "Order does not exist", "data": []}), "NOT_FOUND", "NOT_FOUND"),
    ],
)
def test_error_classification(answer: Any, kind_post: str, kind_get: str) -> None:
    with pytest.raises(VenueError) as post:
        okx(Wire(answer)).place(request())
    assert post.value.kind is VenueErrorKind(kind_post)
    with pytest.raises(VenueError) as get:
        okx(Wire(answer)).get_order("BTC-USDT-SWAP", "dqabc1")
    assert get.value.kind is VenueErrorKind(kind_get)


def test_per_order_codes_from_data() -> None:
    dup = (200, {"code": "1", "msg": "", "data": [{"clOrdId": "dqabc1", "sCode": "51016", "sMsg": "exists"}]})
    with pytest.raises(VenueError) as exc:
        okx(Wire(dup)).place(request())
    assert exc.value.kind is VenueErrorKind.UNKNOWN_OUTCOME  # an earlier attempt reached the venue
    lot = (200, {"code": "1", "msg": "", "data": [{"clOrdId": "dqabc1", "sCode": "51121", "sMsg": "lot"}]})
    with pytest.raises(VenueError) as exc:
        okx(Wire(lot)).place(request())
    assert exc.value.kind is VenueErrorKind.REJECTED and exc.value.venue_code == "51121"
    no_ids = (200, {"code": "0", "data": [{"clOrdId": "other", "ordId": "1", "sCode": "0"}]})
    with pytest.raises(VenueError) as exc:
        okx(Wire(no_ids)).place(request())
    assert exc.value.kind is VenueErrorKind.UNKNOWN_OUTCOME


def test_unknown_order_state_is_not_guessed() -> None:
    wire = Wire(
        (200, {"code": "0", "data": [{"clOrdId": "dqabc1", "ordId": "1", "state": "new_state", "sz": "1"}]})
    )
    with pytest.raises(VenueError) as exc:
        okx(wire).get_order("BTC-USDT-SWAP", "dqabc1")
    assert exc.value.kind is VenueErrorKind.UNKNOWN_OUTCOME


def test_local_rate_limit_stops_before_sending() -> None:
    wire = Wire(*[(200, {"code": "0", "data": []})] * 10)
    adapter = okx(wire)
    for _ in range(10):
        adapter.positions()
    with pytest.raises(VenueError) as exc:
        adapter.positions()
    assert exc.value.kind is VenueErrorKind.RATE_LIMITED and exc.value.venue_code == "LOCAL"
    assert len(wire.sent) == 10


def test_instrument_rules_and_server_time() -> None:
    inst = {
        "instId": "BTC-USDT-SWAP",
        "tickSz": "0.1",
        "lotSz": "0.01",
        "minSz": "0.01",
        "maxLmtSz": "100000",
        "ctVal": "0.01",
        "state": "live",
    }
    wire = Wire((200, {"code": "0", "data": [inst]}), (200, {"code": "0", "data": [{"ts": "1800000000623"}]}))
    adapter = okx(wire)
    rules = adapter.instrument_rules("BTC-USDT-SWAP")
    assert rules.contract_value == Decimal("0.01") and rules.tradable
    assert adapter.instrument_rules("BTC-USDT-SWAP") is rules  # cached, one request
    assert "OK-ACCESS-KEY" not in wire.sent[0][2]  # public endpoint: no credentials sent
    assert adapter.server_time_ns() == 1_800_000_000_623_000_000
    assert adapter.clock_offset_ns == 500_000_000
    assert rules.passive_price(Decimal("60000.17"), Side.BUY) == Decimal("60000.1")
    assert rules.passive_price(Decimal("60000.11"), Side.SELL) == Decimal("60000.2")
    assert rules.size(Decimal("0.019")) == Decimal("0.01")
    assert rules.refusal(Decimal("0.005"), None) is not None


def test_positions_refuse_hedge_mode_and_skip_flat() -> None:
    flat = {"instId": "ETH-USDT-SWAP", "pos": "0", "posSide": "net"}
    held = {"instId": "BTC-USDT-SWAP", "pos": "-0.03", "avgPx": "60000", "posSide": "net"}
    assert [p.size for p in okx(Wire((200, {"code": "0", "data": [flat, held]}))).positions()] == [
        Decimal("-0.03")
    ]
    hedge = {"instId": "BTC-USDT-SWAP", "pos": "1", "posSide": "long"}
    with pytest.raises(VenueError, match="POS_MODE"):
        okx(Wire((200, {"code": "0", "data": [hedge]}))).positions()


def test_credentials_never_print_and_live_keys_are_refused_under_tests(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert "c2VjcmV0" not in repr(CREDS) and "pass-1" not in repr(CREDS)
    monkeypatch.setenv("OKX_LIVE_API_KEY", "k")
    monkeypatch.setenv("OKX_LIVE_SECRET", "s")
    monkeypatch.setenv("OKX_LIVE_PASSPHRASE", "p")
    with pytest.raises(ConfigurationError, match="LIVE_KEYS_FORBIDDEN"):
        OkxCredentials.from_env(Environment.PRODUCTION)
    monkeypatch.delenv("OKX_DEMO_API_KEY", raising=False)
    with pytest.raises(ConfigurationError, match="LIVE_KEYS_MISSING"):
        OkxCredentials.from_env(Environment.TESTNET)


def test_set_net_mode_posts_the_switch_and_checks_the_answer() -> None:
    wire = Wire((200, {"code": "0", "msg": "", "data": [{"posMode": "net_mode"}]}))
    okx(wire).set_net_mode()
    method, url, _, body = wire.sent[0]
    assert (method, url) == ("POST", BASE_URL + "/api/v5/account/set-position-mode")
    assert json.loads(body or b"{}") == {"posMode": "net_mode"}
    wire = Wire((200, {"code": "0", "msg": "", "data": [{"posMode": "long_short_mode"}]}))
    with pytest.raises(VenueError) as err:
        okx(wire).set_net_mode()
    assert err.value.kind is VenueErrorKind.UNKNOWN_OUTCOME


def test_position_stop_closes_the_whole_net_position_at_market() -> None:
    wire = Wire((200, {"code": "0", "msg": "", "data": [{"algoId": "77", "sCode": "0", "sMsg": ""}]}))
    algo = okx(wire).place_position_stop("BTC-USDT-SWAP", Side.SELL, Decimal("50000.1"), "dqsBTC1", "cross")
    assert algo == "77"
    method, url, _, body = wire.sent[0]
    assert (method, url) == ("POST", BASE_URL + "/api/v5/trade/order-algo")
    sent = json.loads(body or b"{}")
    assert sent["closeFraction"] == "1" and sent["reduceOnly"] is True
    assert sent["cxlOnClosePos"] is True and sent["slOrdPx"] == "-1" and sent["side"] == "sell"
    assert sent["slTriggerPx"] == "50000.1" and sent["slTriggerPxType"] == "mark"


def test_position_stop_without_an_algo_id_is_an_unknown_outcome() -> None:
    wire = Wire((200, {"code": "0", "msg": "", "data": [{"algoId": "", "sCode": "0"}]}))
    with pytest.raises(VenueError) as err:
        okx(wire).place_position_stop("BTC-USDT-SWAP", Side.SELL, Decimal("1"), "dqsBTC1", "cross")
    assert err.value.kind is VenueErrorKind.UNKNOWN_OUTCOME


def test_pending_stops_and_cancel_send_the_documented_shapes() -> None:
    pending = {
        "code": "0",
        "msg": "",
        "data": [{"algoId": "9", "algoClOrdId": "dqsBTC1", "side": "sell", "slTriggerPx": "5"}],
    }
    wire = Wire((200, pending), (200, {"code": "0", "msg": "", "data": [{"algoId": "9", "sCode": "0"}]}))
    ex = okx(wire)
    stops = ex.pending_stops("BTC-USDT-SWAP")
    assert stops == [{"algo_id": "9", "client_algo_id": "dqsBTC1", "side": "sell", "trigger": "5"}]
    assert "ordType=conditional" in wire.sent[0][1] and "instId=BTC-USDT-SWAP" in wire.sent[0][1]
    ex.cancel_stops("BTC-USDT-SWAP", ["9"])
    assert json.loads(wire.sent[1][3] or b"[]") == [{"instId": "BTC-USDT-SWAP", "algoId": "9"}]
    ex.cancel_stops("BTC-USDT-SWAP", [])  # nothing to cancel: no request
    assert len(wire.sent) == 2
