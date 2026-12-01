"""Replay frozen signal decisions against matched historical IEX sessions."""
import argparse
from collections import defaultdict
from datetime import date, datetime, timedelta
from statistics import mean

from .broker import AlpacaPaperBroker
from .config import load_settings
from .forward import HORIZON, NY
from .strategy import Bar, moving_average_signal


def history(client, symbol, start, end):
    params = dict(start=start.isoformat(), end=end.isoformat(), timeframe="1Day",
                  adjustment="split", feed="iex", limit=10000, sort="asc")
    bars = []
    seen = set()
    while True:
        response = client.get(f"/v2/stocks/{symbol}/bars", params=params)
        response.raise_for_status()
        page = response.json()
        for row in page["bars"] or []:
            stamp = datetime.fromisoformat(row["t"].replace("Z", "+00:00")).astimezone(NY)
            if stamp.date() <= end:
                bars.append(Bar(symbol, stamp, row["c"]))
        token = page.get("next_page_token")
        if not token:
            break
        if token in seen:
            raise ValueError("Repeated market-data page")
        seen.add(token)
        params["page_token"] = token
    dates = [bar.timestamp.date() for bar in bars]
    if dates != sorted(set(dates)):
        raise ValueError(f"Unordered or repeated dates for {symbol}")
    return bars


def outcomes(bars, benchmark, start, end):
    market = {bar.timestamp.date(): i for i, bar in enumerate(benchmark)}
    for i in range(50, len(bars) - HORIZON):
        day = bars[i].timestamp.date()
        finish = bars[i + HORIZON].timestamp.date()
        j = market.get(day)
        if day < start or finish > end or j is None or j + HORIZON >= len(benchmark):
            continue
        if benchmark[j + HORIZON].timestamp.date() != finish:
            continue
        action = moving_average_signal(bars[i-50:i+1]).action
        stock_return = bars[i + HORIZON].close / bars[i].close - 1
        market_return = benchmark[j + HORIZON].close / benchmark[j].close - 1
        yield day, finish, action, stock_return - market_return


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("start", type=date.fromisoformat)
    parser.add_argument("end", type=date.fromisoformat)
    args = parser.parse_args()
    if args.end <= args.start or args.end >= datetime.now(NY).date():
        parser.error("Choose an increasing range ending before today in New York")
    settings = load_settings()
    broker = AlpacaPaperBroker(settings.alpaca_key, settings.alpaca_secret)
    try:
        series = {s: history(broker.data_client, s, args.start - timedelta(days=120),
                             args.end + timedelta(days=1)) for s in ("AAPL", "MSFT", "SPY")}
    finally:
        broker.close()
    print("Symbol  Signal  Matched  Disjoint  Mean vs SPY (pp)  Beat SPY (%)")
    for symbol in ("AAPL", "MSFT"):
        groups = defaultdict(list)
        disjoint = defaultdict(int)
        last_end = {}
        first_signal = None
        last_outcome = None
        for day, finish, action, excess in outcomes(series[symbol], series["SPY"], args.start, args.end):
            first_signal = first_signal or day
            last_outcome = finish
            groups[action].append(excess)
            if day >= last_end.get(action, date.min):
                disjoint[action] += 1
                last_end[action] = finish
        if not groups:
            raise ValueError(f"No matched historical windows for {symbol}")
        print(f"{symbol} coverage: first scored signal {first_signal}, last outcome {last_outcome}")
        for action, values in sorted(groups.items()):
            print(f"{symbol:6} {action:6} {len(values):7} {disjoint[action]:8} "
                  f"{100*mean(values):17.2f} {100*mean(x > 0 for x in values):13.1f}")


if __name__ == "__main__":
    main()
