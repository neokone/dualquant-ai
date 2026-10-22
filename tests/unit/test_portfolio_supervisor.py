from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest
import yaml

from dualquant.common.errors import ConfigurationError
from dualquant.config.loader import load_config
from dualquant.config.models import DualQuantConfig
from dualquant.risk.kill_switch import KillSwitch, PositionPolicy, Scope
from dualquant.risk.portfolio import EngineSnapshot, PortfolioSupervisor
from tests.conftest import ROOT

S = 1_000_000_000
A, B = "ENGINE_A_CRYPTO", "ENGINE_B_GOLD"


def snap(engine: str, equity: str, sod: str = "20", gross: str = "0", at: int = 0) -> EngineSnapshot:
    return EngineSnapshot(engine, Decimal(equity), Decimal(sod), Decimal(gross), at)


@pytest.fixture
def sup(config: DualQuantConfig) -> PortfolioSupervisor:
    return PortfolioSupervisor(config.risk_platform, KillSwitch(PositionPolicy.KEEP_PROTECTIVE_STOPS), (A, B))


def test_platform_limits_are_protected_and_consistent(config: DualQuantConfig) -> None:
    p = config.risk_platform
    assert p.max_daily_loss == Decimal("0.05") and p.max_gross_notional_usd == Decimal("200")
    with pytest.raises(Exception, match="frozen"):
        p.max_daily_loss = Decimal("0.5")  # type: ignore[misc]


def test_combined_daily_loss_trips_the_platform(sup: PortfolioSupervisor) -> None:
    sup.update(snap(A, "19.6"))
    sup.update(snap(B, "19.5"))
    assert sup.check(1) == []  # 0.9 / 40 = 2.25 % < 5 %
    sup.update(snap(B, "18.4", at=2))  # combined (40 - 38) / 40 = 5 %
    reasons = sup.check(3)
    assert reasons and "daily loss" in reasons[0]
    trip = sup.switch.blocking([(Scope.ENGINE, A)])
    assert trip is not None and trip.scope is Scope.PLATFORM and trip.reason.startswith("PORTFOLIO")
    assert sup.check(4) == []  # already tripped: no second event


def test_gross_exposure_and_leverage(sup: PortfolioSupervisor) -> None:
    sup.update(snap(A, "20", gross="100"))
    sup.update(snap(B, "20", gross="100"))
    assert sup.check(1) == []  # 200 USD gross, leverage 5: at the limits, not beyond
    sup.update(snap(B, "20", gross="101", at=2))
    assert any("gross notional" in r for r in sup.check(3))
    view = sup.view()
    assert view is not None and view.gross_leverage == Decimal("201") / Decimal("40")


def test_stale_and_malformed_engines_trip_their_own_scope(sup: PortfolioSupervisor) -> None:
    sup.update(snap(A, "20", at=0))
    assert sup.check(600 * S) == []
    assert sup.check(601 * S) == [f"{A}: stale"]
    assert sup.switch.blocking([(Scope.ENGINE, A)]) is not None
    assert sup.switch.blocking([(Scope.ENGINE, B)]) is None  # the other engine keeps trading
    sup.update(snap(B, "NaN", at=1))
    assert sup.switch.blocking([(Scope.ENGINE, B)]) is not None
    with pytest.raises(ValueError, match="unsupervised"):
        sup.update(snap("ENGINE_C", "1"))


def test_out_of_order_snapshots_are_ignored(sup: PortfolioSupervisor) -> None:
    sup.update(snap(A, "20", at=10))
    sup.update(snap(A, "1", at=5))
    view = sup.view()
    assert view is not None and view.equity == Decimal("20")


def test_platform_section_is_required(tmp_path: Path) -> None:
    cfg = tmp_path / "config"
    cfg.mkdir()
    for f in (ROOT / "config").glob("*.yaml"):
        (cfg / f.name).write_text(f.read_text())
    risk = yaml.safe_load((cfg / "risk_limits.yaml").read_text())
    risk["platform"]["max_gross_notional_usd"] = "50"  # below one engine's own notional
    (cfg / "risk_limits.yaml").write_text(yaml.safe_dump(risk))
    with pytest.raises(ConfigurationError, match="max_gross_notional_usd"):
        load_config(cfg)
    del risk["platform"]
    (cfg / "risk_limits.yaml").write_text(yaml.safe_dump(risk))
    with pytest.raises(ConfigurationError, match="platform"):
        load_config(cfg)
