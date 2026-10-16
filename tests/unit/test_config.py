from __future__ import annotations

import shutil
from pathlib import Path

import pytest
import yaml

from dualquant.common.errors import ConfigurationError
from dualquant.config.loader import load_config
from dualquant.config.models import ExecutionMode
from tests.conftest import ROOT


def _copy(tmp_path: Path) -> Path:
    target = tmp_path / "config"
    shutil.copytree(ROOT / "config", target)
    return target


def _edit(path: Path, **changes: object) -> None:
    data = yaml.safe_load(path.read_text())
    data.update(changes)
    path.write_text(yaml.safe_dump(data))


def test_repository_config_is_valid(config) -> None:  # type: ignore[no-untyped-def]
    assert config.global_.mode is ExecutionMode.SYNTHETIC_TEST
    assert config.risk_a.fingerprint() == config.risk_a.model_copy().fingerprint()
    assert config.risk_a.max_open_positions != config.risk_b.max_open_positions
    assert config.risk_a.fingerprint() != config.risk_b.fingerprint()


@pytest.mark.parametrize("mode", ["LIVE", "LIVE_CANARY", "LIVE_PAUSED", "TESTNET", "EMERGENCY_STOP"])
def test_config_cannot_enable_real_or_testnet_trading(tmp_path: Path, mode: str) -> None:
    cfg = _copy(tmp_path)
    _edit(cfg / "global_config.yaml", mode=mode)
    with pytest.raises(ConfigurationError, match="cannot be selected"):
        load_config(cfg)


@pytest.mark.parametrize(
    ("file", "changes"),
    [
        ("global_config.yaml", {"typo_field": 1}),
        ("global_config.yaml", {"data_root": "/tmp/store"}),
        ("engine_a_crypto.yaml", {"virtual_capital_usd": "-5"}),
        ("engine_a_crypto.yaml", {"universe": ["BTC", "BTC"]}),
        ("engine_b_gold.yaml", {"instrument_kind": "SPOT"}),
        (
            "engine_a_crypto.yaml",
            {"costs": {"maker_fee_bps": "NaN", "taker_fee_bps": "5", "slippage_bps": "1"}},
        ),
    ],
)
def test_invalid_config_rejected(tmp_path: Path, file: str, changes: dict[str, object]) -> None:
    cfg = _copy(tmp_path)
    _edit(cfg / file, **changes)
    with pytest.raises(ConfigurationError):
        load_config(cfg)


def test_inconsistent_risk_limits_rejected(tmp_path: Path) -> None:
    cfg = _copy(tmp_path)
    risk = yaml.safe_load((cfg / "risk_limits.yaml").read_text())
    risk["engine_a"]["max_daily_loss"] = "0.5"  # above max_drawdown 0.10
    (cfg / "risk_limits.yaml").write_text(yaml.safe_dump(risk))
    with pytest.raises(ConfigurationError, match="max_daily_loss"):
        load_config(cfg)


def test_missing_file(tmp_path: Path) -> None:
    cfg = _copy(tmp_path)
    (cfg / "risk_limits.yaml").unlink()
    with pytest.raises(ConfigurationError) as err:
        load_config(cfg)
    assert err.value.code == "CONFIG_MISSING"
