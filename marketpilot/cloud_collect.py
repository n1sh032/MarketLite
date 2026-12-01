"""One read-only IEX collection, run inside the private collector repository."""
from dataclasses import asdict
from datetime import datetime, timezone
import json
import os
from pathlib import Path

from .broker import AlpacaPaperBroker
from .data import validate_bars
from .forward import NY, STUDY, observe
from .storage import Store
from .strategy import moving_average_signal


def collect(directory, broker, clock=lambda: datetime.now(timezone.utc)):
    directory.mkdir(exist_ok=True)
    history = directory / "forward.jsonl"
    legacy = directory / "forward.json"
    latest = directory / "latest.json"
    store = Store("")  # SQLite manages a temporary, disk-backed research database.
    try:
        if history.exists() or legacy.exists():
            with (history if history.exists() else legacy).open() as source, store.connection:
                rows = (json.loads(line) for line in source) if history.exists() else json.load(source)
                store.connection.executemany(
                    """INSERT INTO forward_sessions(study,symbol,day,action,recorded_at,
                       reference_close,end_day,price_return) VALUES(?,?,?,?,?,?,?,?)""",
                    rows,
                )
        readings = []
        for symbol in ("AAPL", "MSFT", "SPY"):
            bars = broker.daily_bars(symbol, now=clock())
            recorded = clock().astimezone(NY)
            validate_bars(bars, now=recorded)
            signal = moving_average_signal(bars)
            if signal.symbol != symbol or signal.slow_sma is None:
                raise ValueError(f"Incomplete signal for {symbol}")
            day = signal.timestamp.astimezone(NY).date()
            observe(store, signal, bars, now=recorded)
            reading = asdict(signal)
            reading.update(timestamp=signal.timestamp.isoformat(), bar_date=day.isoformat(),
                           checked_at=recorded.isoformat())
            readings.append(reading)
        captured = store.connection.execute(
            """SELECT symbol,day,action,recorded_at FROM forward_sessions
               WHERE study=? AND action IS NOT NULL AND day=(
                 SELECT MAX(day) FROM forward_sessions WHERE study=? AND action IS NOT NULL)
               ORDER BY symbol""", (STUDY, STUDY))
        report = dict(checked_at=clock().isoformat(), readings=readings,
                      last_collection=[dict(r) for r in captured],
                      scorecard=store.forward_summary(STUDY))
        staging = history.with_suffix(".tmp")
        with staging.open("w") as output:
            for row in store.connection.execute(
                """SELECT study,symbol,day,action,recorded_at,reference_close,end_day,price_return
                   FROM forward_sessions ORDER BY study,symbol,day"""):
                output.write(json.dumps(list(row), separators=(",", ":")) + "\n")
        staging.replace(history)
        latest.write_text(json.dumps(report, indent=2) + "\n")
        return report
    finally:
        store.close()


if __name__ == "__main__":
    broker = AlpacaPaperBroker(os.environ["ALPACA_PAPER_API_KEY"], os.environ["ALPACA_PAPER_API_SECRET"])
    try:
        collect(Path("results"), broker)
    finally:
        broker.close()
