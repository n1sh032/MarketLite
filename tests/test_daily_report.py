from datetime import datetime
from types import SimpleNamespace

from marketpilot.broker import BrokerError
from marketpilot.daily_report import collect
from marketpilot.scheduler import NEW_YORK
from marketpilot.storage import Store


def test_daily_report_checks_fills_positions_and_run_date(tmp_path):
    store = Store(tmp_path / "paper.db")
    now = datetime(2025, 3, 10, 17, tzinfo=NEW_YORK)
    activity = dict(id="fill", order_id="order", transaction_time=now.isoformat(),
                    symbol="SPY", side="buy", qty="1", cum_qty="1", price="11")
    broker = SimpleNamespace(fills_between=lambda start, end: [activity])
    order = dict(client_order_id="local", filled_qty="1", filled_at=now.isoformat())
    store.record_order("local", "SPY", "buy", 1, "filled", "order", order)
    positions = [dict(symbol="SPY", qty="1")]
    def reconcile():
        return {"cash": "99"}, positions, [order]
    try:
        with store.connection:
            store.connection.executemany("INSERT INTO audit(event,details,created_at) VALUES(?, '{}', ?)",
                                         [("analysis_completed", "2025-03-10 03:59:00"),
                                          ("analysis_completed", "2025-03-10 04:00:00")])
        report = collect(store, broker, reconcile, now)
        assert report["status"] == "matched"
        assert report["runs"] == {"analysis_completed": 1}
        assert report["fills"][0]["price"] == "11"
        assert store.daily_report("2025-03-10") == report
        positions.clear()
        activity["cum_qty"] = "2"
        report = collect(store, broker, reconcile, now)
        assert report["status"] == "review needed"
        assert len(report["issues"]) == 2
        def offline():
            raise BrokerError("Paper broker is unavailable")
        failed = collect(store, broker, offline, now)
        assert failed["status"] == "unavailable"
        assert failed["last_successful_check"] == report
        assert "fills" not in failed
    finally:
        store.close()
