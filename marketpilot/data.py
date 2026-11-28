from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo
import math

from .strategy import Bar


def demo_bars(symbol: str, count: int = 80, *, now: datetime | None = None) -> list[Bar]:
    """Stable illustrative weekday closes on a synthetic New York schedule."""
    ny = ZoneInfo("America/New_York")
    current = now.astimezone(ny) if now is not None else datetime.now(ny)
    day = current.date()
    if current.hour < 16:
        day -= timedelta(days=1)
    symbol = symbol.upper()
    phase = sum(i * ord(char) for i, char in enumerate(symbol, start=1))
    bars = []
    while len(bars) < count:
        if day.weekday() < 5:
            index = day.toordinal() + phase
            close = 80 + phase % 60 + 8 * math.sin(index / 17) + 3 * math.sin(index / 5)
            stamp = datetime.combine(day, time(16), ny).astimezone(timezone.utc)
            bars.append(Bar(symbol, stamp, close))
        day -= timedelta(days=1)
    return list(reversed(bars))


def validate_bars(bars: list[Bar], *, max_age_days: int = 5, now: datetime | None = None) -> None:
    if not bars:
        raise ValueError("No market bars returned")
    now = now or datetime.now(timezone.utc)
    now = now.replace(tzinfo=timezone.utc) if now.tzinfo is None else now.astimezone(timezone.utc)
    timestamps = [bar.timestamp.replace(tzinfo=timezone.utc) if bar.timestamp.tzinfo is None else bar.timestamp.astimezone(timezone.utc) for bar in bars]
    latest = max(timestamps)
    if latest > now:
        raise ValueError("Market data contains a future bar")
    if (now - latest).total_seconds() > max_age_days * 86400:
        raise ValueError("Market data is stale")
    dates = [timestamp.date() for timestamp in timestamps]
    if len(dates) != len(set(dates)):
        raise ValueError("Duplicate daily bars returned")
    if any(not bar.complete or not math.isfinite(bar.close) or bar.close <= 0 for bar in bars):
        raise ValueError("Bars must be completed with positive closes")
