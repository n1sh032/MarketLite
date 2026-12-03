from datetime import datetime

from marketpilot.cloud_schedule import decision


def test_actual_new_york_clock_controls_retries_across_utc_midnight():
    def run(stamp, rows=()):
        return decision("schedule", datetime.fromisoformat(stamp), {"last_collection": rows})[0]

    assert not run("2026-12-02T17:51:30+00:00")
    assert run("2026-12-02T21:15:00+00:00")
    assert run("2026-12-05T04:15:00+00:00")  # Friday in New York
    assert not run("2026-12-05T05:01:00+00:00")
    assert run("2026-07-01T20:15:00+00:00")
    rows = [{"day": "2026-12-02", "symbol": s} for s in ("AAPL", "MSFT", "SPY")]
    assert run("2026-12-03T03:15:00+00:00", rows[:2])
    assert not run("2026-12-03T03:15:00+00:00", rows)
    assert run("2026-12-03T21:15:00+00:00", rows)
