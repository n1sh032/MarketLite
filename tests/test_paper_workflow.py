import asyncio
import json
import multiprocessing
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from threading import Event

import pytest
from fastapi import HTTPException

from marketpilot import app as desk
from marketpilot.pair import issue
from marketpilot.broker import BrokerError
from marketpilot.storage import Store
from marketpilot.strategy import Bar


class PaperAccount:
    def __init__(self):
        self.submissions = 0
        self.history = []
        self.outcome = "accepted"

    def daily_bars(self, symbol):
        today = datetime.now(timezone.utc) - timedelta(hours=1)
        return [Bar(symbol, today - timedelta(days=50-i), 101 if i == 50 else 100)
                for i in range(51)]

    def account(self):
        return {"equity": "10000", "last_equity": "10000"}

    def positions(self):
        return []

    def orders(self):
        return self.history.copy()

    def submit_order(self, **intent):
        self.submissions += 1
        if self.outcome == "rejected":
            raise BrokerError("Rejected")
        order = dict(intent, id="paper-1", status="accepted")
        self.history.append(order)
        if self.outcome == "timeout":
            raise BrokerError("Acknowledgment lost", uncertain=True)
        return order


@pytest.fixture
def paper(monkeypatch, tmp_path):
    account = PaperAccount()
    monkeypatch.setattr(desk, "broker", account)
    monkeypatch.setattr(desk, "settings", replace(desk.settings, symbols=("AAPL",), paper_orders_enabled=True))
    monkeypatch.setattr(desk, "store", Store(tmp_path / "desk.db"))
    monkeypatch.setattr(desk, "state", dict(desk.state, paused=False, emergency_stop=False, reconciled=True))
    yield account
    desk.store.close()


def run():
    return desk.run_analysis(desk.RunRequest(submit_paper_orders=True, confirmed=True))


def _run_paper_session(broker_file, recovered, signal_time):
    from fastapi.testclient import TestClient

    account = PaperAccount()
    account.daily_bars = lambda symbol: [
        Bar(symbol, signal_time - timedelta(days=50-i), 101 if i == 50 else 100)
        for i in range(51)
    ]
    desk.broker = account
    desk.settings = replace(desk.settings, symbols=("AAPL",), paper_orders_enabled=True)
    account.close = lambda: None
    if recovered:
        order = json.loads(broker_file.read_text())
        stamp = datetime.now(timezone.utc).isoformat()
        order.update(status="filled", filled_qty="1", filled_avg_price="101", filled_at=stamp)
        account.history.append(order)
        account.positions = lambda: [dict(symbol="AAPL", qty="1", market_value="101")]
        account.account = lambda: dict(cash="9899", equity="10000", last_equity="10000")
        account.fills_between = lambda start, end: [
            dict(id="fill-1", order_id=order["id"], symbol="AAPL", side="buy",
                 transaction_time=stamp, qty="1", cum_qty="1", price="101")
        ]
    else:
        account.outcome = "timeout"
    with TestClient(desk.app, base_url="http://localhost") as client:
        assert client.post("/api/pair", json={"token": issue(desk.store)}).status_code == 200
        if recovered:
            report = client.post("/api/daily-report", json={}).json()
            assert report["status"] == "matched" and len(report["fills"]) == 1
            assert report["broker_positions"] == {"AAPL": "1"}
        response = client.post("/api/run", json={"submit_paper_orders": True, "confirmed": True})
        assert response.status_code == 200
        if recovered:
            assert account.submissions == 0
            assert desk.store.execution_ledger()[0]["filled_quantity"] == 1
        else:
            assert account.submissions == 1
            assert desk.store.execution_ledger()[0]["status"] == "submitting"
            broker_file.write_text(json.dumps(account.history[0]))


def test_paper_trial_after_a_process_restart(tmp_path, monkeypatch):
    monkeypatch.setenv("MARKETPILOT_DATABASE", str(tmp_path / "trial.sqlite3"))
    monkeypatch.setenv("ALPACA_PAPER_API_KEY", " ")
    monkeypatch.setenv("ALPACA_PAPER_API_SECRET", " ")
    monkeypatch.setenv("MARKETPILOT_PAPER_ORDERS_ENABLED", "false")
    signal_time = datetime.now(timezone.utc) - timedelta(hours=1)
    for recovered in (False, True):
        worker = multiprocessing.get_context("spawn").Process(
            target=_run_paper_session, args=(tmp_path / "broker.json", recovered, signal_time)
        )
        worker.start()
        worker.join(45)
        if worker.is_alive():
            worker.terminate()
            worker.join()
            pytest.fail("Paper trial process timed out")
        assert worker.exitcode == 0


def test_stop_survives_database_reopen_and_requires_explicit_clear(paper, tmp_path):
    asyncio.run(desk.emergency_stop())
    desk.store.close()
    desk.store = Store(tmp_path / "desk.db")
    desk.state["emergency_stop"] = desk.store.emergency_stopped()
    with pytest.raises(HTTPException) as stopped:
        asyncio.run(run())
    assert stopped.value.status_code == 409
    with pytest.raises(HTTPException):
        asyncio.run(desk.clear_stop(desk.ClearStopRequest()))
    assert desk.store.emergency_stopped()
    asyncio.run(desk.clear_stop(desk.ClearStopRequest(confirmed=True)))
    assert not desk.store.emergency_stopped()
    assert paper.submissions == 0


def test_stop_during_portfolio_read(paper, monkeypatch):
    entered, release = Event(), Event()

    def slow_positions():
        entered.set()
        assert release.wait(5)
        return []

    monkeypatch.setattr(paper, "positions", slow_positions)

    async def scenario():
        task = asyncio.create_task(run())
        try:
            assert await asyncio.to_thread(entered.wait, 5)
            await desk.emergency_stop()
        finally:
            release.set()
        with pytest.raises(HTTPException) as err:
            await task
        assert err.value.status_code == 409

    asyncio.run(scenario())
    assert paper.submissions == 0
    assert desk.store.rows("orders") == []


@pytest.mark.parametrize("outcome,initial", [("accepted","accepted"), ("rejected","rejected"), ("timeout","submitting")])
def test_restart_never_resubmits(paper, tmp_path, outcome, initial):
    paper.outcome = outcome
    asyncio.run(run())
    assert desk.store.rows("orders")[0]["status"] == initial
    desk.store.close()
    desk.store = Store(tmp_path / "desk.db")
    if paper.history:
        paper.history[0].update(status="filled", filled_qty="1")
    desk.reconcile_paper_state()
    assert desk.store.rows("orders")[0]["status"] == ("filled" if paper.history else "rejected")
    result = asyncio.run(run())
    assert not result["signals"][0]["risk"]["approved"]
    assert paper.submissions == 1


def test_browser_controls_require_local_json(paper):
    import httpx

    async def scenario():
        transport = httpx.ASGITransport(app=desk.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
            assert (await client.get("/api/dashboard")).status_code == 401
            assert (await client.get("/api/daily-report/2026-01-01")).status_code == 401
            assert (await client.post("/api/run", json={})).status_code == 401
            token = issue(desk.store)
            assert (await client.post("/api/pair", json={"token": token})).status_code == 200
            assert (await client.post("/api/pair", json={"token": token})).status_code == 403
            assert (await client.post("/api/run", json={"price": 10})).status_code == 422
            assert (await client.post("/api/run", json={"confirmed": "true"})).status_code == 422
            assert (await client.post("/api/run", json={"submit_paper_orders": True, "quantity": -1})).status_code == 422
            foreign = await client.post("/api/pause", json={}, headers={"Origin": "https://example.org"})
            assert foreign.status_code == 403
            form = await client.post("/api/pause", data={"toggle": "1"})
            assert form.status_code == 415
            assert not desk.state["paused"]
            local = await client.post("/api/pause", json={}, headers={"Origin": "http://localhost"})
            assert local.json()["paused"]
            dashboard = (await client.get("/api/dashboard")).json()
            assert dashboard["paper"]
            assert dashboard["exposure"] == 0
    asyncio.run(scenario())


def test_pending_buy_reserves_last_position_slot(paper, monkeypatch):
    monkeypatch.setattr(desk, "risk_limits", replace(desk.risk_limits, max_positions=1))
    desk.store.record_order("unknown-msft", "MSFT", "buy", 1, "submitting")
    signal = asyncio.run(run())["signals"][0]
    assert "Maximum open positions reached" in signal["risk"]["reasons"]
    assert paper.submissions == 0


def test_recovery_outside_recent_page_and_quiet_refresh(paper, monkeypatch):
    desk.store.record_order("old", "SPY", "buy", 1, "submitting")
    lookup = []
    def find(client_id):
        lookup.append(client_id)
        return dict(client_order_id=client_id, id="broker-old", status="filled")

    monkeypatch.setattr(paper, "order_by_client_id", find, raising=False)
    desk.dashboard()
    desk.dashboard()
    assert lookup == ["old"]
    assert not desk.store.has_open_order("SPY")
    assert desk.store.rows("orders")[0]["status"] == "filled"
    assert [e["event"] for e in desk.store.rows("audit")] == ["broker_reconciled"]
    assert paper.submissions == 0


def test_unchanged_recent_order_does_not_generate_audit_noise(paper):
    desk.store.record_order("id", "SPY", "buy", 1, "submitting")
    paper.history.append(dict(client_order_id="id", id="broker", status="accepted"))
    desk.dashboard()
    desk.dashboard()
    assert len(desk.store.rows("audit")) == 1
    paper.history[0]["status"] = "filled"
    desk.dashboard()
    assert len(desk.store.rows("audit")) == 2


def test_missing_lookup_keeps_symbol_blocked(paper, monkeypatch):
    desk.store.record_order("missing", "SPY", "buy", 1, "submitting")
    monkeypatch.setattr(paper, "order_by_client_id", lambda _: None, raising=False)
    desk.dashboard()
    assert desk.store.has_open_order("SPY")
    assert paper.submissions == 0


def test_dashboard_preserves_original_decision_after_reconciliation(paper):
    result = asyncio.run(run())
    original = result["signals"][0]
    paper.history[0].update(status="filled", filled_qty="1", filled_avg_price="102")
    desk.store.record_signal(dict(original, action="hold", reason="later correction"))
    dashboard = desk.dashboard()
    entry = dashboard["execution_ledger"][0]
    assert dashboard["signals"][0]["action"] == "hold"
    assert entry["signal"]["action"] == "buy"
    assert entry["reference_close"] == 101
    assert entry["adverse_bps"] == pytest.approx(10000/101)
