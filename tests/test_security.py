from contextlib import closing
from hashlib import sha256
import subprocess

from marketpilot.cloud_sync import read_cloud
from marketpilot.pair import issue
from marketpilot.storage import Store


def test_pairing_digest_expires_and_reissuing_invalidates_previous_link():
    with closing(Store(":memory:")) as store:
        old = issue(store)
        new = issue(store)
        assert not store.consume_pairing_digest(sha256(old.encode()).hexdigest())
        with store.connection:
            store.connection.execute("UPDATE settings SET value=json_set(value,'$[1]',0) WHERE key='operator_pair'")
        assert not store.consume_pairing_digest(sha256(new.encode()).hexdigest())


def test_git_receives_no_broker_secrets_or_oversized_report(monkeypatch, tmp_path):
    monkeypatch.setenv("ALPACA_PAPER_API_SECRET", "unit-test-placeholder")
    commands = []
    def run(args, *, env, **kwargs):
        assert "ALPACA_PAPER_API_SECRET" not in env
        commands.append(args[3])
        return subprocess.CompletedProcess(args, 0, stdout="131073", stderr="")
    monkeypatch.setattr(subprocess, "run", run)
    assert read_cloud(tmp_path) == {"online": False, "report": None}
    assert commands == ["fetch", "cat-file"]
