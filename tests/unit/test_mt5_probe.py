from __future__ import annotations

import importlib.util
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("mt5_probe", ROOT / "scripts/mt5_demo_limit_probe.py")
assert _spec is not None and _spec.loader is not None
probe = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(probe)


class FakeMT5(ModuleType):
    """Scripted terminal: quotes advance on every read; a limit fills when the quote crosses it."""

    ORDER_TYPE_BUY, ORDER_TYPE_SELL, ORDER_TYPE_BUY_LIMIT, ORDER_TYPE_SELL_LIMIT = 0, 1, 2, 3
    POSITION_TYPE_BUY, POSITION_TYPE_SELL = 0, 1
    TRADE_ACTION_DEAL, TRADE_ACTION_PENDING, TRADE_ACTION_REMOVE = 1, 5, 8
    ORDER_TIME_GTC, ORDER_FILLING_FOK, ORDER_FILLING_IOC, ORDER_FILLING_RETURN = 0, 0, 1, 2
    TRADE_RETCODE_DONE = 10009
    ACCOUNT_TRADE_MODE_DEMO = 0

    def __init__(self, quotes: list[tuple[float, float]], trade_mode: int = 0) -> None:
        super().__init__("MetaTrader5")
        self.quotes, self.i, self.trade_mode = quotes, 0, trade_mode
        self.orders: dict[int, dict[str, Any]] = {}
        self.positions: dict[int, SimpleNamespace] = {}
        self.deals: list[SimpleNamespace] = []
        self.sent: list[dict[str, Any]] = []
        self.next_ticket = 100

    def _quote(self) -> SimpleNamespace:
        bid, ask = self.quotes[min(self.i, len(self.quotes) - 1)]
        self.i += 1
        q = SimpleNamespace(bid=bid, ask=ask, time_msc=1_000 * self.i, time=self.i)
        for ticket, o in list(self.orders.items()):
            buy = o["type"] == self.ORDER_TYPE_BUY_LIMIT
            if (buy and ask <= o["price"]) or (not buy and bid >= o["price"]):
                del self.orders[ticket]
                deal = SimpleNamespace(order=ticket, time_msc=q.time_msc, price=o["price"])
                deal.volume, deal.commission, deal.fee = o["volume"], -0.05, 0.0
                self.deals.append(deal)
                ptype = self.POSITION_TYPE_BUY if buy else self.POSITION_TYPE_SELL
                pos = SimpleNamespace(ticket=ticket, type=ptype, volume=o["volume"], magic=o["magic"])
                self.positions[ticket] = pos
        return q

    def symbol_info_tick(self, symbol: str) -> SimpleNamespace:
        return self._quote()

    def order_send(self, req: dict[str, Any]) -> SimpleNamespace:
        self.sent.append(req)
        if req["action"] == self.TRADE_ACTION_PENDING:
            self.next_ticket += 1
            self.orders[self.next_ticket] = dict(req)
            return SimpleNamespace(retcode=self.TRADE_RETCODE_DONE, order=self.next_ticket, comment="")
        if req["action"] == self.TRADE_ACTION_REMOVE:
            self.orders.pop(req["order"], None)
            return SimpleNamespace(retcode=self.TRADE_RETCODE_DONE, order=req["order"], comment="")
        self.positions.pop(req["position"], None)
        return SimpleNamespace(retcode=self.TRADE_RETCODE_DONE, order=0, price=req["price"], comment="")

    def orders_get(self, ticket: int | None = None, symbol: str | None = None) -> tuple[Any, ...]:
        if ticket is not None:
            return (ticket,) if ticket in self.orders else ()
        return tuple(SimpleNamespace(ticket=t, magic=o["magic"]) for t, o in self.orders.items())

    def positions_get(self, symbol: str | None = None) -> tuple[Any, ...]:
        return tuple(self.positions.values())

    def history_deals_get(self, since: datetime, until: datetime) -> tuple[Any, ...]:
        # deals carry SERVER-time stamps (Dukascopy demo: UTC+3), like the real terminal
        return tuple(d for d in self.deals if since <= getattr(d, "time_server", since) <= until)


INFO = SimpleNamespace(point=0.01, digits=2, trade_stops_level=0, volume_min=0.01, filling_mode=1)


@pytest.fixture(autouse=True)
def fast(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [0.0]

    def sleep(s: float) -> None:
        clock[0] += s

    monkeypatch.setattr(probe.time, "sleep", sleep)
    monkeypatch.setattr(probe.time, "monotonic", lambda: clock[0])


def test_buy_limit_fills_when_the_ask_crosses_and_is_closed() -> None:
    mt5 = FakeMT5([(4000.00, 4000.10)] * 3 + [(3999.90, 4000.00)] + [(3999.80, 3999.90)] * 2000)
    out = probe.one_round(mt5, "XAUUSD", INFO, "buy", 60.0)
    assert out["status"] == "filled" and out["limit"] == 4000.00
    assert out["fill_price"] == 4000.00 and out["first_cross_ms"] is not None
    assert out["markout_1s_usd_per_oz"] == pytest.approx(-0.15)  # the price kept falling: adverse
    assert not mt5.positions and out["close"]["result"].startswith("close")
    assert all(r.get("magic") == probe.MAGIC for r in mt5.sent)
    assert all(r.get("volume", 0.01) == 0.01 for r in mt5.sent)


def test_unfilled_limit_is_removed() -> None:
    mt5 = FakeMT5([(4000.00, 4000.10)] * 5000)
    out = probe.one_round(mt5, "XAUUSD", INFO, "sell", 5.0)
    assert out["status"] == "not_filled" and not mt5.orders and not mt5.positions


def test_cleanup_only_touches_its_own_orders() -> None:
    mt5 = FakeMT5([(4000.00, 4000.10)] * 10)
    mt5.orders[7] = {"type": 2, "price": 1.0, "volume": 0.01, "magic": 999}
    mt5.orders[8] = {"type": 2, "price": 1.0, "volume": 0.01, "magic": probe.MAGIC}
    mt5.positions[9] = SimpleNamespace(ticket=9, type=0, volume=0.01, magic=probe.MAGIC)
    mt5.positions[10] = SimpleNamespace(ticket=10, type=0, volume=0.01, magic=1)
    probe.cleanup(mt5, "XAUUSD", INFO)
    assert set(mt5.orders) == {7} and set(mt5.positions) == {10}


def test_a_real_account_gets_no_order(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    mt5 = FakeMT5([(4000.00, 4000.10)] * 10, trade_mode=2)  # 2 = ACCOUNT_TRADE_MODE_REAL
    mt5.account_info = lambda: SimpleNamespace(trade_mode=2, company="X")  # type: ignore[attr-defined]
    mt5.shutdown = lambda: None  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "MetaTrader5", mt5)
    monkeypatch.setattr(probe, "start_terminal", lambda *a: True)
    monkeypatch.setenv("MT5_DEMO_LOGIN", "123")
    monkeypatch.setenv("MT5_DEMO_PASSWORD", "p")
    monkeypatch.setenv("MT5_DEMO_SERVER", "s")
    monkeypatch.setattr(sys, "argv", ["probe", "--terminal", "t", "--out", str(tmp_path)])
    assert probe.main() == 4
    assert mt5.sent == []
    assert "rounds" in json.loads((tmp_path / "mt5_limit_probe.json").read_text())


def test_a_missing_symbol_reports_similar_names(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    mt5 = FakeMT5([(4000.00, 4000.10)] * 10)
    mt5.account_info = lambda: SimpleNamespace(trade_mode=0, company="X")  # type: ignore[attr-defined]
    mt5.shutdown = lambda: None  # type: ignore[attr-defined]
    mt5.symbol_select = lambda name, enable: False  # type: ignore[attr-defined]
    mt5.last_error = lambda: (-1, "unknown symbol")  # type: ignore[attr-defined]
    names = ("EURUSD", "XAUUSD", "BTCUSD", "ETHUSD")
    mt5.symbols_get = lambda: tuple(SimpleNamespace(name=n) for n in names)  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "MetaTrader5", mt5)
    monkeypatch.setattr(probe, "start_terminal", lambda *a: True)
    for k, v in (("MT5_DEMO_LOGIN", "123"), ("MT5_DEMO_PASSWORD", "p"), ("MT5_DEMO_SERVER", "s")):
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(sys, "argv", ["probe", "--terminal", "t", "--out", str(tmp_path), "--symbol", "BTC"])
    assert probe.main() == 5
    assert mt5.sent == []
    report = json.loads((tmp_path / "mt5_limit_probe.json").read_text())
    assert report["similar_symbols"] == ["XAUUSD", "BTCUSD", "ETHUSD"]


def test_deals_stamped_in_server_time_are_found() -> None:
    mt5 = FakeMT5([(4000.00, 4000.10)])
    server_now = datetime.now(UTC) + timedelta(hours=3)
    mt5.deals = [SimpleNamespace(order=7, time_server=server_now, price=4000.0)]
    assert len(probe.deals_of(mt5, 7, datetime.now(UTC))) == 1
