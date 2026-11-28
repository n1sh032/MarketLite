"""Read collector evidence from SQLite without contacting the broker."""
import argparse
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3

from .forward import STUDY
from .scheduler import NEW_YORK, next_run


def report(database, now=None):
    current = (now or datetime.now(timezone.utc)).astimezone(NEW_YORK)
    slot = current.replace(hour=16, minute=15, second=0, microsecond=0)
    if slot > current:
        slot -= timedelta(days=1)
    while slot.weekday() >= 5:
        slot -= timedelta(days=1)
    since = slot.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    with closing(sqlite3.connect(Path(database).resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        started = db.execute("SELECT MIN(created_at) FROM audit WHERE event='paper_trading_started'").fetchone()[0]
        last = db.execute("SELECT MAX(created_at) FROM audit WHERE event='analysis_completed'").fetchone()[0]
        marker = db.execute(
            """SELECT event, created_at FROM audit WHERE event IN
               ('scheduler_started','scheduler_completed','scheduler_error')
               AND created_at >= ? ORDER BY id DESC LIMIT 1""", (since,)
        ).fetchone()
        observed = db.execute(
            """SELECT COUNT(*) FROM forward_sessions
               WHERE study=? AND day=? AND action IS NOT NULL""", (STUDY, slot.date().isoformat())
        ).fetchone()[0]
    if marker:
        status = {"scheduler_started": "started; completion unconfirmed",
                  "scheduler_completed": "completed", "scheduler_error": "failed"}[marker[0]]
    elif not started or started > since:
        status = "no scheduled run due since collection began"
    else:
        status = "no scheduler evidence for this slot"
    return {"Latest weekday slot (New York)": slot.isoformat(timespec="minutes"),
            "Scheduled job": status, "Signals captured for slot date": observed,
            "Last completed analysis (UTC, manual or scheduled)": last or "none",
            "Next planned slot (New York)": next_run(current).isoformat(timespec="minutes")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    args = parser.parse_args()
    try:
        result = report(args.database)
    except sqlite3.Error as exc:
        parser.exit(1, f"Cannot read collector database: {exc}\n")
    for label, value in result.items():
        print(f"{label}: {value}")


if __name__ == "__main__":
    main()
