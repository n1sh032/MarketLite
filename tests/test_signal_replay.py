from datetime import datetime, timedelta

import pytest

from marketpilot.forward import NY
from marketpilot.signal_replay import outcomes
from marketpilot.strategy import Bar


def test_replay_uses_only_prior_closes_and_matches_both_dates():
    start = datetime(2025, 1, 1, tzinfo=NY)
    stock = [Bar("AAPL", start + timedelta(days=i), 100 if i < 50 else 110 if i < 70 else 121)
             for i in range(72)]
    market = [Bar("SPY", b.timestamp, 100 if i < 70 else 102) for i, b in enumerate(stock)]
    lower, upper = stock[50].timestamp.date(), stock[70].timestamp.date()
    rows = list(outcomes(stock, market, lower, upper))
    assert len(rows) == 1
    assert rows[0][:3] == (lower, upper, "buy")
    assert rows[0][3] == pytest.approx(.08)
    assert not list(outcomes(stock, market[:55] + market[56:], lower, upper))
    assert not list(outcomes(stock, market, lower, upper - timedelta(days=1)))
