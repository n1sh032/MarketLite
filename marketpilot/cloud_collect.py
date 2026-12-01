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
    history = directory / "forward.json"
    latest = directory / "latest.json"
    store = Store(":memory:")
    try:
        if history.exists():
            with store.connection:
                store.connection.executemany(
                    """INSERT INTO forward_sessions(study,symbol,day,action,recorded_at,
                       reference_close,end_day,price_return) VALUES(?,?,?,?,?,?,?,?)""",
                    json.loads(history.read_text()),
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
        rows = [list(row) for row in store.connection.execute(
            """SELECT study,symbol,day,action,recorded_at,reference_close,end_day,price_return
               FROM forward_sessions ORDER BY study,symbol,day"""
        )]
        captured = [dict(symbol=r[1], day=r[2], action=r[3], recorded_at=r[4])
                    for r in rows if r[3] is not None]
        last_day = max((r["day"] for r in captured), default=None)
        report = dict(checked_at=clock().isoformat(), readings=readings,
                      last_collection=[r for r in captured if r["day"] == last_day],
                      scorecard=store.forward_summary(STUDY))
        history.write_text(json.dumps(rows, indent=1) + "\n")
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
