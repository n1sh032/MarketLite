from datetime import datetime, timedelta
import json
from types import SimpleNamespace

from marketpilot.cloud_collect import collect
from marketpilot.forward import NY
from marketpilot.strategy import Bar


def test_preview_and_retry_preserve_first_after_close_observation(tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_EVENT_NAME", "schedule")
    monkeypatch.setenv("GITHUB_RUN_ID", "123")
    receipt = tmp_path / "last_scheduled_capture.json"
    close = datetime(2026, 12, 1, 16, 15, tzinfo=NY)
    def bars(symbol, now):
        last = close.replace(hour=0, minute=0)
        if now < close:
            last -= timedelta(days=1)
        price = 99 if now > close else 101
        return [Bar(symbol, last - timedelta(days=50-i), 100 if i < 50 else price)
                for i in range(51)]
    broker = SimpleNamespace(daily_bars=bars)
    preview = collect(tmp_path, broker, lambda: close - timedelta(hours=9))
    assert len(preview["readings"]) == 3 and preview["last_collection"] == []
    assert not receipt.exists()
    first = collect(tmp_path, broker, lambda: close)
    assert [row["action"] for row in first["last_collection"]] == ["buy"] * 3
    saved = json.loads(receipt.read_text())
    assert saved == {"day": "2026-12-01", "event": "schedule", "run_id": "123",
                     "observations": first["last_collection"]}
    # Simulate the previous deployment's on-disk format.
    stream = tmp_path / "forward.jsonl"
    (tmp_path / "forward.json").write_text(json.dumps(
        [json.loads(line) for line in stream.read_text().splitlines()]))
    stream.unlink()
    monkeypatch.setenv("GITHUB_RUN_ID", "124")
    retry = collect(tmp_path, broker, lambda: close + timedelta(hours=1))
    assert json.loads(receipt.read_text()) == saved
    monkeypatch.setenv("GITHUB_EVENT_NAME", "workflow_dispatch")
    manual = tmp_path / "manual"
    collect(manual, broker, lambda: close)
    assert not (manual / receipt.name).exists()
    assert retry["last_collection"] == first["last_collection"]
    assert [row["action"] for row in retry["readings"]] == ["sell"] * 3
    assert retry["scorecard"] == first["scorecard"]
    assert stream.exists()
