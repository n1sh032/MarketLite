from marketpilot.storage import Store


def test_duplicate_signal_and_order_are_idempotent(tmp_path):
    store=Store(tmp_path/"test.sqlite3")
    signal={"symbol":"AAPL","action":"hold","timestamp":"2025-01-01T00:00:00+00:00"}
    store.record_signal(signal);store.record_signal(signal)
    store.record_order("once","AAPL","buy",1,"submitting")
    store.record_order("once","AAPL","buy",1,"accepted")
    assert len(store.rows("signals"))==1
    assert store.signals()[0]["action"]=="hold"
    assert store.signals()[0]["timestamp"]==signal["timestamp"]
    assert len(store.rows("orders"))==1
    assert store.rows("orders")[0]["status"]=="accepted"
    assert store.has_order("once")
    assert store.has_open_order("AAPL")
    refreshed=store.reconcile_orders([{"client_order_id":"once","id":"broker-1","symbol":"AAPL","status":"filled"}])
    assert refreshed==1
    assert store.rows("orders")[0]["status"]=="filled"
    assert not store.has_open_order("AAPL")
    store.audit("risk_decision",{"approved":False})
    assert store.rows("audit")[0]["event"]=="risk_decision"
    store.audit("analysis_completed",{"count":3})
    assert store.latest_event_at("analysis_completed") is not None
    store.close()


def test_corrected_signal_replaces_original_payload():
    store = Store(":memory:")
    try:
        original = dict(symbol="SPY", timestamp="2025-02-07", action="buy", reason="cross")
        revised = dict(original, action="hold", reason="corrected close")
        for signal in (original, revised, revised):
            store.record_signal(signal)
        assert store.signals() == [revised]
        assert store.rows("signals")[0]["action"] == "hold"
    finally:
        store.close()


def test_decision_is_atomic_and_survives_broker_updates(tmp_path):
    db = tmp_path / "ledger.db"
    first, second = Store(db), Store(db)
    try:
        signal = dict(action="buy", timestamp="2025-01-01", reason="original")
        assert first.reserve_order("once", "SPY", "buy", 1, 100, signal)
        assert not second.reserve_order("once", "SPY", "buy", 1, 200, dict(reason="later"))
        assert second.execution_ledger()[0]["fill_price"] is None
        first.reconcile_orders([dict(client_order_id="once", id="1", status="partially_filled",
                                     filled_avg_price="101", filled_qty="0.5")])
    finally:
        first.close()
        second.close()
    reopened = Store(db)
    try:
        entry = reopened.execution_ledger()[0]
        assert entry["signal"] == signal
        assert entry["filled_quantity"] == 0.5
        assert round(entry["adverse_bps"], 6) == 100
        reopened.record_order("legacy", "SPY", "sell", 1, "filled", payload={"filled_avg_price":"98","filled_qty":"1"})
        assert reopened.execution_ledger()[0]["adverse_bps"] is None
        reopened.reserve_order("sell", "SPY", "sell", 1, 100, {"action":"sell"})
        reopened.record_order("sell", "SPY", "sell", 1, "filled", payload={"filled_avg_price":"99","filled_qty":"1"})
        assert round(reopened.execution_ledger()[0]["adverse_bps"], 6) == 100
    finally:
        reopened.close()
