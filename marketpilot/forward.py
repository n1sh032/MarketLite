"""Prospective 20-session signal study on the Alpaca IEX daily feed."""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
STUDY = "iex-sma20-50-20sessions-v1"
HORIZON = 20


def observe(store, signal, bars, now=None):
    now = (now or datetime.now(timezone.utc)).astimezone(NY)
    if not bars or signal.fast_sma is None or signal.slow_sma is None:
        return
    sessions = [(b.timestamp.astimezone(NY).date(), b.close) for b in bars]
    dates = [day.isoformat() for day, _ in sessions]
    if dates != sorted(set(dates)) or bars[-1].timestamp != signal.timestamp:
        raise ValueError("Forward study needs ordered, unique sessions matching the signal")
    timely = now.date() == sessions[-1][0] and now.hour >= 16
    outcomes = {}
    for i in range(len(sessions) - HORIZON):
        # Use both closes from one split-adjusted response on the scoring date.
        outcomes[dates[i]] = (dates[i + HORIZON], sessions[i + HORIZON][1] / sessions[i][1] - 1)
    store.update_forward(STUDY, signal, dates, timely, sessions[-1][1], now.isoformat(), outcomes)
