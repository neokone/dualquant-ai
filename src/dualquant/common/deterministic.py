"""Seeded randomness (spec §9.2): every stochastic component draws from a named, recorded stream."""

from __future__ import annotations

import hashlib

import numpy as np


class SeedRegistry:
    """Derives independent, reproducible generators per component from one root seed."""

    def __init__(self, root_seed: int) -> None:
        if not 0 <= root_seed < 2**63:
            raise ValueError("root_seed must be in [0, 2**63)")
        self.root_seed = root_seed
        self._issued: dict[str, int] = {}

    def seed_for(self, component: str) -> int:
        if not component:
            raise ValueError("component name required")
        digest = hashlib.sha256(f"{self.root_seed}:{component}".encode()).digest()
        seed = int.from_bytes(digest[:8], "big") >> 1
        self._issued[component] = seed
        return seed

    def generator(self, component: str) -> np.random.Generator:
        return np.random.default_rng(self.seed_for(component))

    def manifest(self) -> dict[str, int]:
        """Seeds actually issued, to be stored with the experiment record."""
        return dict(sorted(self._issued.items()))
