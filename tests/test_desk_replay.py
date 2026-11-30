from datetime import datetime
from dataclasses import replace

import pytest

from marketpilot.desk_replay import NY, Session, replay
from marketpilot.risk import RiskLimits
from marketpilot.strategy import Bar


def sessions(symbol):
    return [Session(Bar(symbol, datetime(2025, 1, day, tzinfo=NY), close), opening, dividend)
            for day, opening, close, dividend in [(2, 10, 10, 0), (3, 20, 22, 1), (6, 22, 25, 1)]]


def test_next_open_dividend_entitlement_and_shared_position_limit():
    book = {s: sessions(s) for s in ("AAPL", "MSFT")}
    limits = replace(RiskLimits(), max_positions=1)
    result = replay(book, 2025, "hold", capital=1000, cost_bps=10, limits=limits)
    assert result["cash"] == pytest.approx(980.98)
    assert result["equity"] == pytest.approx(1005.98)
    assert result["dividends"] == 1
    assert result["fills"] == 1
    assert result["rejection_reasons"] == {"Maximum open positions reached": 1}


def test_fill_gap_cannot_overdraw_cash():
    limits = replace(RiskLimits(), max_symbol_allocation=1)
    result = replay({"SPY": sessions("SPY")}, 2025, "hold", capital=15, limits=limits)
    assert result["cash"] == 15
    assert result["fills"] == 0
    assert result["rejection_reasons"] == {"Insufficient cash at fill": 1}


def test_monthly_signal_waits_for_rollover_then_trades_at_following_open():
    rows = [Session(Bar("SPY", datetime(2024, month, 28, tzinfo=NY), 10), 10)
            for month in range(6, 13)]
    for month, day, opening, close in [(1, 31, 10, 20), (2, 3, 88, 1), (2, 4, 32, 34)]:
        rows.append(Session(Bar("SPY", datetime(2025, month, day, tzinfo=NY), close), opening))

    def run(history):
        return replay({"SPY": history}, 2025, "8-month", capital=1000, cost_bps=0)

    assert run(rows[:-1])["fills"] == 0
    result = run(rows)
    assert result["fills"] == 1
    assert result["cash"] == 968
    assert result["equity"] == 1002
    assert run([row for row in rows if row.bar.timestamp.month != 9])["fills"] == 0


def test_passive_timing_is_zero_and_gains_reconcile_after_fees():
    result = replay({"SPY": sessions("SPY")}, 2025, "hold", capital=1000, cost_bps=10)
    gains = result["attribution"]["SPY"]
    assert gains == {"mean_shares": 1, "holding_gain": 6, "timing_gain": 0}
    assert gains["holding_gain"] - result["fees"] == pytest.approx(result["equity"] - 1000)


def test_rotations_shift_all_symbols_together():
    from marketpilot.desk_replay import timing_rotations
    result = timing_rotations([((1, 0), (3, 9)), ((0, 1), (8, 2)), ((1, 1), (1, 4))])
    # Actual: 3 + 2 + 5. Other schedules: 12 + 8 + 4 and 9 + 10 + 1.
    assert result == dict(actual_gross=10, alternative_count=2, alternative_median=22,
                          better=2, tied=0)


def test_constant_holdings_tie_on_all_shifts():
    result = replay({"SPY": sessions("SPY")}, 2025, "hold", capital=1000, timing_check=True)
    check = result["timing_rotations"]
    assert check["tied"] == check["alternative_count"] == 1
    assert check["actual_gross"] == pytest.approx(result["equity"] - 1000 + result["fees"])


@pytest.mark.parametrize("closes,held,expected", [
    ([2, 2, 3, 4], 0, "buy"), ([2, 2, 3, 1], 0, "hold"),
    ([2, 2, 3, 3], 0, "hold"), ([2, 2, 3, 4], 1, "hold"),
    ([3, 3, 2, 1], 1, "sell"), ([3, 3, 2, 4], 1, "hold"),
])
def test_confirmed_cross(closes, held, expected):
    from marketpilot.desk_replay import confirmed_cross
    window = [Bar("SPY", datetime(2025, 1, i+2, tzinfo=NY), close) for i, close in enumerate(closes)]
    assert confirmed_cross(window, held, fast=1, slow=2) == expected


def test_exponential_reference_waits_for_warmup_and_next_open():
    from datetime import timedelta
    start = datetime(2025, 1, 1, tzinfo=NY)
    rows = [Session(Bar("SPY", start + timedelta(days=i), 100 if i < 63 else 102), 100 if i < 64 else 103)
            for i in range(65)]
    result = replay({"SPY": rows}, 2025, "ewmac", capital=1000, cost_bps=0)
    assert result["fills"] == 1
    assert result["cash"] == 897
    assert result["equity"] == 999
