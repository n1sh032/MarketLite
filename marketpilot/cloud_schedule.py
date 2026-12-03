"""Decide whether a hosted attempt still needs to collect this session."""
from datetime import datetime
import json
import os
from pathlib import Path
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")


def decision(event, now, latest):
    if event == "workflow_dispatch":
        return True, "Manual data check"
    local = now.astimezone(NY)
    if local.weekday() >= 5 or local.hour < 16:
        return False, "Outside the New York weekday after-close window"
    today = local.date().isoformat()
    captured = {row["symbol"] for row in latest.get("last_collection", []) if row["day"] == today}
    if {"AAPL", "MSFT", "SPY"} <= captured:
        return False, "All three observations already saved for " + today
    return True, "Checking the close for " + today


if __name__ == "__main__":
    path = Path("results/latest.json")
    collect, reason = decision(os.environ["GITHUB_EVENT_NAME"], datetime.now(NY),
                               json.loads(path.read_text()) if path.exists() else {})
    with open(os.environ["GITHUB_OUTPUT"], "a") as out:
        print(f"collect={str(collect).lower()}", file=out)
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as summary:
        print(reason, file=summary)
