"""Finite, versioned parameter search spaces (spec §12.4)."""

from __future__ import annotations

import hashlib
import itertools
import json
from collections.abc import Callable
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator

Value = int | float | bool


class SearchSpace(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    name: str = Field(pattern=r"^[a-z0-9_]{2,40}$")
    version: Annotated[int, Field(ge=1)]
    hypothesis_id: str
    grid: dict[str, tuple[Value, ...]]
    max_combinations: Annotated[int, Field(ge=1, le=1000)] = 64

    @model_validator(mode="after")
    def _finite(self) -> SearchSpace:
        if not self.grid or any(len(v) == 0 or len(set(v)) != len(v) for v in self.grid.values()):
            raise ValueError("grid axes must be non-empty and without duplicates")
        size = 1
        for v in self.grid.values():
            size *= len(v)
        if size > self.max_combinations:
            raise ValueError(f"grid has {size} combinations > max_combinations {self.max_combinations}")
        return self

    def digest(self) -> str:
        body = {"name": self.name, "v": self.version, "h": self.hypothesis_id, "grid": self.grid}
        return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()[:16]

    def combinations(
        self, valid: Callable[[dict[str, Value]], bool] = lambda _: True
    ) -> list[dict[str, Value]]:
        keys = sorted(self.grid)
        combos = [
            dict(zip(keys, vals, strict=True)) for vals in itertools.product(*(self.grid[k] for k in keys))
        ]
        return [c for c in combos if valid(c)]


def param_key(params: dict[str, Value]) -> str:
    return json.dumps(params, sort_keys=True)
