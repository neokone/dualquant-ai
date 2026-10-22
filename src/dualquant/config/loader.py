"""Load and validate the configuration directory at startup (spec §6.1)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from dualquant.common.errors import ConfigurationError
from dualquant.config.models import DualQuantConfig

FILES = {
    "global": "global_config.yaml",
    "engine_a": "engine_a_crypto.yaml",
    "engine_b": "engine_b_gold.yaml",
    "risk_limits": "risk_limits.yaml",
}


def _read(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise ConfigurationError("CONFIG_MISSING", f"missing configuration file {path}")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigurationError("CONFIG_UNPARSABLE", f"{path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigurationError("CONFIG_NOT_MAPPING", f"{path} must contain a mapping")
    return data


def load_config(directory: Path) -> DualQuantConfig:
    raw = {key: _read(directory / name) for key, name in FILES.items()}
    risk = raw["risk_limits"]
    if set(risk) != {"engine_a", "engine_b", "platform"}:
        raise ConfigurationError(
            "RISK_SECTIONS", "risk_limits.yaml must define exactly engine_a, engine_b and platform"
        )
    try:
        return DualQuantConfig.model_validate(
            {
                "global": raw["global"],
                "engine_a": raw["engine_a"],
                "engine_b": raw["engine_b"],
                "risk_a": risk["engine_a"],
                "risk_b": risk["engine_b"],
                "risk_platform": risk["platform"],
            }
        )
    except ValidationError as exc:
        raise ConfigurationError("CONFIG_INVALID", str(exc)) from exc
