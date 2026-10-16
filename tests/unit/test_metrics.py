from __future__ import annotations

from decimal import Decimal

import pytest

from dualquant.statistics.metrics import compute_metrics

S = 1_000_000_000


def curve(values: list[float]) -> list[tuple[int, Decimal]]:
    return [(i * 60 * S, Decimal(str(v))) for i, v in enumerate(values)]


def test_known_curve() -> None:
    m = compute_metrics(curve([100, 110, 99, 120]), [Decimal(10), Decimal(-11), Decimal(21)], 120.0, 525_600)
    assert m.net_pnl == 20 and m.total_return == pytest.approx(0.2)
    assert m.max_drawdown == pytest.approx(0.1)  # 110 -> 99
    assert m.max_drawdown_duration_s == 120  # below the 110 peak from t=60s to t=180s
    assert m.win_rate == pytest.approx(2 / 3) and m.profit_factor == pytest.approx(31 / 11)
    assert m.usd_per_calendar_second == pytest.approx(20 / 180)
    assert m.usd_per_exposed_second == pytest.approx(20 / 120)
    assert any(w.startswith("SMALL_SAMPLE") for w in m.warnings)


def test_undefined_metrics_are_none_with_reason() -> None:
    m = compute_metrics(curve([100, 100, 100]), [], 0.0, 525_600)
    assert m.sharpe is None and "sharpe" in m.undefined
    assert m.profit_factor is None and m.win_rate is None and "trades" in m.undefined
    assert m.usd_per_exposed_second is None and m.usd_per_calendar_second == 0


@pytest.mark.parametrize(
    "bad", [[(0, Decimal(1))], [(1, Decimal(1)), (1, Decimal(2))], [(0, Decimal(0)), (1, Decimal(1))]]
)
def test_invalid_curves(bad: list[tuple[int, Decimal]]) -> None:
    with pytest.raises(ValueError):
        compute_metrics(bad, [], 0.0, 1.0)
