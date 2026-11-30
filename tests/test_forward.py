from dataclasses import replace
from datetime import datetime, timedelta

import pytest

from marketpilot.forward import NY, STUDY, observe
from marketpilot.storage import Store
from marketpilot.strategy import Bar, Signal


def test_benchmark_uses_only_scored_pairs_with_identical_dates():
    store = Store(":memory:")
    try:
        with store.connection:
            store.connection.executemany(
                "INSERT INTO forward_sessions(study,symbol,day,end_day,action,price_return) VALUES(?,?,?,?,?,?)",
                [(STUDY, "AAPL", "2025-01-02", "2025-01-31", "buy", .03),
                 (STUDY, "SPY", "2025-01-02", "2025-01-31", "hold", .05),
                 (STUDY, "AAPL", "2025-01-03", "2025-02-03", "buy", .10),
                 (STUDY, "SPY", "2025-01-03", "2025-02-04", "hold", .04),
                 ("other", "SPY", "2025-01-03", "2025-02-03", "hold", .20),
                 (STUDY, "MSFT", "2025-01-06", None, "sell", None)],
            )
        rows = {row["symbol"]: row for row in store.forward_summary(STUDY)}
        assert rows["AAPL"]["scored"] == 2
        assert rows["AAPL"]["matched_sessions"] == 1
        assert rows["AAPL"]["mean_return"] == pytest.approx(.065)
        assert rows["AAPL"]["mean_excess_return"] == pytest.approx(-.02)
        for symbol in ("SPY", "MSFT"):
            assert rows[symbol]["matched_sessions"] == 0
            assert rows[symbol]["mean_excess_return"] is None
    finally:
        store.close()


def test_forward_study_freezes_calls_and_scores_only_after_twenty_sessions(tmp_path):
    now = datetime(2025, 1, 2, 16, 15, tzinfo=NY)
    bars = []
    while len(bars) < 22:
        if now.weekday() < 5:
            bars.append(Bar("SPY", now.replace(hour=0, minute=0), 100 + len(bars)))
        now += timedelta(days=1)
    first = Signal("SPY", "buy", bars[0].timestamp, 101, 100, "cross")
    db = tmp_path / "forward.db"
    store = Store(db)
    def capture(signal, window, hour=17):
        observe(store, signal, window, now=window[-1].timestamp.replace(hour=hour))

    capture(first, bars[:1], 15)
    assert store.forward_summary(STUDY) == []
    capture(first, bars[:1])
    capture(replace(first, action="sell"), bars[:1])
    store.close()
    store = Store(db)
    try:
        capture(replace(first, timestamp=bars[19].timestamp, action="hold"), bars[:20])
        rows = {r["action"]: r for r in store.forward_summary(STUDY)}
        assert rows["buy"]["scored"] == 0
        assert rows[None]["sessions"] == 18
        assert "sell" not in rows
        capture(replace(first, timestamp=bars[20].timestamp, action="hold"), bars[:21])
        corrected = [replace(bar, close=bar.close/2) for bar in bars]
        corrected[20] = replace(corrected[20], close=200)
        capture(replace(first, timestamp=bars[21].timestamp, action="hold"), corrected)
        rows = {r["action"]: r for r in store.forward_summary(STUDY)}
        assert rows["buy"]["scored"] == 1
        assert rows["buy"]["mean_return"] == pytest.approx(.20)
        assert rows["hold"]["scored"] == 0
        assert rows[None]["scored"] == 0
        statements = []
        store.connection.set_trace_callback(statements.append)
        capture(replace(first, timestamp=bars[21].timestamp, action="sell"), corrected)
        assert not any(sql.startswith(("INSERT", "UPDATE", "DELETE")) for sql in statements)
        assert store.forward_summary(STUDY) == list(rows.values())
    finally:
        store.close()
