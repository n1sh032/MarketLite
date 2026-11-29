from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from marketpilot.research import evaluate, targets
from marketpilot.strategy import Bar, moving_average_signal


def bar(month, day, close):
    return Bar("TEST", datetime(2020, month, day, tzinfo=timezone.utc), close)


def test_monthly_trade_pays_cost_and_cannot_capture_execution_day_jump():
    bars = [bar(1, 31, 10), bar(2, 28, 20), bar(3, 2, 40), bar(3, 3, 44)]
    assert list(targets(bars, 2, 2020)) == [0, 0, 1, 1]
    growth, drawdown, _, trades = evaluate(bars, 2, 2020, 2020, 5)
    assert (1 + growth) ** (4 / 252) == pytest.approx(0.9995 * 1.1)
    assert drawdown == pytest.approx(-0.0005)
    assert trades == 1


def test_future_prices_do_not_change_earlier_positions():
    bars = [bar(1, 31, 10), bar(2, 28, 20), bar(3, 2, 40)]
    extended = bars + [bar(3, 31, 1), bar(4, 1, 5)]
    assert list(targets(extended, 2, 2020))[:3] == list(targets(bars, 2, 2020))


def test_daily_positions_match_individual_desk_decisions():
    start = datetime(2019, 10, 1, tzinfo=timezone.utc)
    bars = [Bar("TEST", start + timedelta(days=i), 100 + (i // 25 % 3) * 0.01)
            for i in range(300)]
    bars[148] = replace(bars[148], complete=False)
    bars[208], bars[209] = bars[209], bars[208]
    expected = []
    position = 0
    for i, session in enumerate(bars):
        if i and min(session.timestamp.year, bars[i - 1].timestamp.year) >= 2020:
            action = moving_average_signal(bars[max(0, i - 51):i]).action
            if action != "hold":
                position = int(action == "buy")
        expected.append(position)
    assert set(expected) == {0, 1}
    assert list(targets(bars, "20/50", 2020)) == expected
