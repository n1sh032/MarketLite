from datetime import datetime
import sqlite3

import pytest

from marketpilot.collector_health import report
from marketpilot.scheduler import NEW_YORK
from marketpilot.storage import Store


def test_missing_database_is_not_created(tmp_path):
    path = tmp_path / "missing.db"
    with pytest.raises(sqlite3.OperationalError):
        report(path)
    assert not path.exists()


def test_manual_run_is_not_evidence_of_scheduler_completion(tmp_path):
    path = tmp_path / "paper.db"
    store = Store(path)
    now = datetime(2025, 1, 4, 8, tzinfo=NEW_YORK)
    try:
        def event(name, stamp):
            with store.connection:
                store.connection.execute("INSERT INTO audit(event, details, created_at) VALUES(?, '{}', ?)",
                                         (name, stamp))
        event("paper_trading_started", "2025-01-03 20:00:00")
        event("analysis_completed", "2025-01-03 21:16:00")
        assert report(path, now)["Scheduled job"] == "no scheduler evidence for this slot"
        event("scheduler_started", "2025-01-03 21:17:00")
        assert "completion unconfirmed" in report(path, now)["Scheduled job"]
        event("scheduler_error", "2025-01-03 21:18:00")
        assert report(path, now)["Scheduled job"] == "failed"
        event("scheduler_completed", "2025-01-03 21:20:00")
        result = report(path, now)
        assert result["Scheduled job"] == "completed"
        assert result["Signals captured for slot date"] == 0
        assert result["Next planned slot (New York)"].startswith("2025-01-06T16:15")
    finally:
        store.close()
