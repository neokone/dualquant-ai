"""Cost scenarios (spec §10): base, degraded and stress, applied to every cost component."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum


class CostScenario(StrEnum):
    BASE = "BASE"
    DEGRADED = "DEGRADED"
    STRESS = "STRESS"


@dataclass(frozen=True, slots=True)
class CostMultipliers:
    fees: Decimal
    spread: Decimal
    slippage_probability: Decimal
    carry: Decimal
    latency: Decimal


SCENARIOS: dict[CostScenario, CostMultipliers] = {
    CostScenario.BASE: CostMultipliers(Decimal(1), Decimal(1), Decimal("0.2"), Decimal(1), Decimal(1)),
    CostScenario.DEGRADED: CostMultipliers(
        Decimal("1.5"), Decimal(2), Decimal("0.5"), Decimal("1.5"), Decimal(3)
    ),
    CostScenario.STRESS: CostMultipliers(Decimal(3), Decimal(5), Decimal(1), Decimal(3), Decimal(10)),
}
