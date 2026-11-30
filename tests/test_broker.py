import httpx
import pytest

from marketpilot.broker import AlpacaPaperBroker, BrokerError, PAPER_URL


def broker_with(handler):
    broker = AlpacaPaperBroker("paper-key", "paper-secret")
    broker.client.close()
    broker.client = httpx.Client(
        base_url=PAPER_URL,
        transport=httpx.MockTransport(handler),
        headers={"APCA-API-KEY-ID": "paper-key", "APCA-API-SECRET-KEY": "paper-secret"},
    )
    return broker


@pytest.mark.parametrize("repeat", [False, True])
def test_fill_activity_pagination_uses_last_id_and_detects_repeats(repeat):
    from datetime import datetime, timedelta, timezone
    start = datetime(2025, 1, 2, tzinfo=timezone.utc)
    broker = AlpacaPaperBroker("paper-key", "paper-secret")
    def handler(request):
        assert request.url.path == "/v2/account/activities/FILL"
        if "page_token" not in request.url.params:
            return httpx.Response(200, json=[{"id": str(i)} for i in range(100)])
        assert request.url.params["page_token"] == "99"
        return httpx.Response(200, json=[{"id": "99" if repeat else "100"}])
    broker.client.close()
    broker.client = httpx.Client(base_url=PAPER_URL, transport=httpx.MockTransport(handler))
    try:
        if repeat:
            with pytest.raises(BrokerError, match="repeated"):
                broker.fills_between(start, start + timedelta(days=1))
        else:
            assert len(broker.fills_between(start, start + timedelta(days=1))) == 101
    finally:
        broker.close()


def test_order_timeout_is_uncertain_and_is_not_retried():
    calls = 0

    def timeout(request):
        nonlocal calls
        calls += 1
        raise httpx.ReadTimeout("simulated timeout")

    broker = broker_with(timeout)
    try:
        with pytest.raises(BrokerError) as error:
            broker.submit_order(symbol="AAPL", side="buy", quantity=1, client_order_id="once")
        assert error.value.uncertain
        assert calls == 1
    finally:
        broker.close()


def test_rejected_order_is_definitive():
    broker = broker_with(lambda request: httpx.Response(403, json={"message": "rejected"}))
    try:
        with pytest.raises(BrokerError, match="403") as error:
            broker.submit_order(symbol="AAPL", side="buy", quantity=1, client_order_id="once")
        assert not error.value.uncertain
    finally:
        broker.close()


def test_read_only_get_retries_temporary_errors():
    calls = 0

    def flaky(request):
        nonlocal calls
        calls += 1
        if calls < 3:
            return httpx.Response(503, json={"message": "temporary"})
        return httpx.Response(200, json={"equity": "1000"})

    broker = broker_with(flaky)
    try:
        assert broker.account()["equity"] == "1000"
        assert calls == 3
    finally:
        broker.close()


@pytest.mark.parametrize("day,hour,latest", [(6, 15, 5), (6, 16, 6), (7, 10, 6)])
def test_latest_completed_close(day, hour, latest):
    from datetime import datetime
    from zoneinfo import ZoneInfo

    ny = ZoneInfo("America/New_York")
    now = datetime(2026, 11, day, hour, tzinfo=ny)

    def prices(request):
        params = request.url.params
        assert params["sort"] == "desc"
        cutoff = datetime.fromisoformat(params["end"])
        bars = []
        for date in (6, 5, 4, 3):
            timestamp = datetime(2026, 11, date, tzinfo=ny)
            if timestamp <= cutoff:
                bars.append({"t": timestamp.isoformat(), "c": date})
        return httpx.Response(200, json={"bars": bars[:int(params["limit"])]})

    broker = broker_with(lambda _: httpx.Response(500))
    broker.data_client.close()
    broker.data_client = httpx.Client(base_url="https://data.alpaca.markets", transport=httpx.MockTransport(prices))
    try:
        bars = broker.daily_bars("AAPL", limit=2, now=now)
        assert [bar.close for bar in bars] == [latest - 1, latest]
    finally:
        broker.close()


@pytest.mark.parametrize("status,body", [(503, {}), (408, {}), (200, {})])
def test_missing_order_acknowledgment_stays_uncertain(status, body):
    broker = broker_with(lambda _: httpx.Response(status, json=body))
    try:
        with pytest.raises(BrokerError) as error:
            broker.submit_order(symbol="AAPL", side="buy", quantity=1, client_order_id="once")
        assert error.value.uncertain
    finally:
        broker.close()


@pytest.mark.parametrize("status", [200, 404, 403])
def test_client_id_lookup_handles_missing_and_broker_failure(status):
    def handle(request):
        assert request.url.path == "/v2/orders:by_client_order_id"
        assert request.url.params["client_order_id"] == "my order"
        return httpx.Response(status, json={"client_order_id": "my order", "status": "filled"})
    broker = broker_with(handle)
    try:
        if status == 403:
            with pytest.raises(BrokerError):
                broker.order_by_client_id("my order")
        else:
            order = broker.order_by_client_id("my order")
            assert order is None if status == 404 else order["status"] == "filled"
    finally:
        broker.close()
