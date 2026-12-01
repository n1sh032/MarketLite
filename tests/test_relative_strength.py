from datetime import datetime, timedelta

import pytest

from marketpilot.desk_replay import Session
from marketpilot.forward import NY
from marketpilot.relative_strength import replay
from marketpilot.strategy import Bar


def series(symbol, closes, opens):
    first = datetime(2025, 1, 1, tzinfo=NY)
    return [Session(Bar(symbol, first + timedelta(days=i), close), opening)
            for i, (close, opening) in enumerate(zip(closes, opens, strict=True))]


def test_filtered_entry_uses_next_open_and_sell_uses_ordinary_cross():
    closes = [100] * 60 + [101, 95, 120]
    stock = series("AAPL", closes, [100] * 61 + [110, 90])
    spy = series("SPY", [100] * 63, [100] * 63)
    start, end = (stock[i].bar.timestamp.date() for i in (60, 62))
    for rule in ("baseline", "filtered"):
        gain, _, _, fills = replay({"AAPL": stock}, spy, start, end, rule, 20)
        assert fills == 2
        assert gain == pytest.approx(90 * .998 / (110 * 1.002) - 1)


def test_tied_strength_expires_even_if_stock_outperforms_on_next_day():
    stock = series("AAPL", [100] * 60 + [101, 103, 105], [100] * 63)
    spy = series("SPY", [100] * 60 + [101, 101, 101], [100] * 63)
    start, end = (stock[i].bar.timestamp.date() for i in (60, 62))
    assert replay({"AAPL": stock}, spy, start, end, "filtered", 5) == (0, 0, 0, 0)


def test_partial_passive_keeps_reserve_and_charges_only_invested_amount():
    stock = series("AAPL", [100] * 62 + [120], [100] * 63)
    start, end = (stock[i].bar.timestamp.date() for i in (60, 62))
    gain, _, _, fills = replay({"AAPL": stock}, stock, start, end, "passive", 20,
                               passive_allocation=.4)
    assert fills == 1
    assert gain == pytest.approx(.6 + .4 * 1.2 / 1.002 - 1)
