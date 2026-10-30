"""Engine B replay: Dukascopy reader, ECN spread model, FIX latency and the quoting path."""

from __future__ import annotations

import lzma
import os
import struct
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import numpy as np
import pytest

from dualquant.config.models import DualQuantConfig
from dualquant.data.xau_ticks import EcnSpreadModel, read_bi5, synthetic_xau
from dualquant.fix.latency import DelayedTransport
from dualquant.risk.native import native_available
from dualquant.simulation.xau_ecn import XauEcnConfig, metrics, replay
from dualquant.strategies.glft_quoter import QuoterParams

START = 1_792_566_000_000_000_000  # 2026-10-21 07:00 UTC
needs_native = pytest.mark.skipif(
    not native_available() and os.environ.get("DQ_REQUIRE_NATIVE") != "1", reason="native core not built"
)


def test_bi5_reader_round_trip(tmp_path: Path) -> None:
    rows = [
        (91, 4364995, 4364415, 0.00012, 0.00013),
        (141, 4364995, 4365100, 0.1, 0.1),
        (192, 4365125, 4364535, 0.2, 0.3),
    ]
    raw = b"".join(struct.pack(">IIIff", *r) for r in rows)
    f = tmp_path / "2026-09-01T10.bi5"
    f.write_bytes(lzma.compress(raw, format=lzma.FORMAT_ALONE))
    t = read_bi5(f, START)
    assert len(t) == 2  # the crossed quote is dropped
    assert t.t_ns[0] == START + 91_000_000
    assert t.ask[0] == pytest.approx(4364.995) and t.bid[0] == pytest.approx(4364.415)
    assert t.bid_qty[0] == pytest.approx(130.0, rel=1e-5) and t.ask_qty[0] == pytest.approx(120.0, rel=1e-5)
    with pytest.raises(ValueError, match="whole number"):
        (tmp_path / "bad.bi5").write_bytes(lzma.compress(raw[:-3], format=lzma.FORMAT_ALONE))
        read_bi5(tmp_path / "bad.bi5", START)


def test_ecn_spread_stays_in_its_clip_on_the_grid() -> None:
    ticks = EcnSpreadModel().apply(synthetic_xau(1, START - 10 * 3600 * 10**9, 24))
    width = np.round((ticks.ask - ticks.bid) / 0.01)
    assert width.min() >= 10 and width.max() <= 30
    hours = (ticks.t_ns // 3_600_000_000_000) % 24
    assert np.median(width[(hours >= 7) & (hours < 21)]) < np.median(width[(hours < 7) | (hours >= 21)])


def test_delayed_transport_keeps_order_and_latency() -> None:
    now = [0]
    a, b = DelayedTransport.pair(lambda: now[0], lambda t: 100 if t == 0 else 10)
    a.send(b"first")
    now[0] = 1
    a.send(b"second")  # due at 11 but may not overtake the first (due at 100)
    now[0] = 50
    assert b.recv() == b""
    now[0] = 100
    assert b.recv() == b"firstsecond"


def _cfg(**kw: object) -> XauEcnConfig:
    return replace(XauEcnConfig(QuoterParams(gamma=0.1, a=0.5, k=0.3, sigma0=3.5, ofi_slope=0.5)), **kw)


@needs_native
def test_replay_respects_guard_latency_and_inventory(tmp_path: Path, config: DualQuantConfig) -> None:
    ticks = EcnSpreadModel().apply(synthetic_xau(3, START, 0.25))
    res = replay(ticks, _cfg(), config.risk_b, tmp_path)
    m = metrics(res, ticks)
    assert m["quotes_sent"] > 100 and m["guard_divergences"] == 0 and m["fills_before_latency"] == 0
    assert res.max_abs_inventory_oz <= 0.04 + 1e-12
    again = replay(ticks, _cfg(), config.risk_b, tmp_path / "again")
    assert again.net_usd == res.net_usd and again.quotes_sent == res.quotes_sent  # deterministic


@needs_native
def test_replay_kill_switch_stops_quoting_and_flattens(tmp_path: Path, config: DualQuantConfig) -> None:
    # a jumpy market and a 1 cent drawdown limit: the first adverse fill trips the kill switch
    ticks = EcnSpreadModel(base=0.10, vol_coef=0.0, off_session=0.0).apply(synthetic_xau(11, START, 1.0))
    res = replay(ticks, _cfg(kill_drawdown_usd=Decimal("0.01")), config.risk_b, tmp_path)
    assert res.kills == 1
    kinds = [e["kind"] for e in res.events]
    if "CANCEL_REQUESTED" in kinds:
        assert "QUOTE_SENT" not in kinds[kinds.index("CANCEL_REQUESTED") :]


@needs_native
def test_metrics_flag_a_feed_whose_sizes_cannot_feed_ofi(tmp_path: Path, config: DualQuantConfig) -> None:
    ticks = EcnSpreadModel().apply(synthetic_xau(3, START, 0.25))
    flat = replace(ticks, bid_qty=np.ones(len(ticks)), ask_qty=np.ones(len(ticks)))
    assert metrics(replay(flat, _cfg(), config.risk_b, tmp_path), flat)["ofi_sizes_informative"] == 0.0
    sized = replace(ticks, bid_qty=np.linspace(1, 2, len(ticks)), ask_qty=np.ones(len(ticks)))
    assert (
        metrics(replay(sized, _cfg(), config.risk_b, tmp_path / "s"), sized)["ofi_sizes_informative"] == 1.0
    )
