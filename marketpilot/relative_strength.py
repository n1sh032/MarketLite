"""Paired next-open replay for the frozen relative-strength experiment."""
import argparse
from datetime import date, datetime
import json
import math
from pathlib import Path
from statistics import mean

from .desk_replay import Session
from .forward import NY
from .strategy import Bar, moving_average_signal

GROUPS = (("AAPL", "MSFT"), ("JPM", "XOM", "JNJ", "WMT", "KO", "CAT"))
PERIODS = ((date(2004, 1, 2), date(2009, 12, 31)), (date(2021, 1, 4), date(2026, 11, 30)))


def load(directory, symbol):
    chart = json.loads((directory / f"{symbol}.json").read_bytes())["chart"]["result"][0]
    if chart["meta"]["symbol"] != symbol or chart["meta"]["currency"] != "USD":
        raise ValueError(f"Unexpected symbol or currency for {symbol}")
    quote = chart["indicators"]["quote"][0]
    adjusted = chart["indicators"]["adjclose"][0]["adjclose"]
    rows = []
    for t, opening, close, adj in zip(chart["timestamp"], quote["open"], quote["close"], adjusted, strict=True):
        if any(x is None or not math.isfinite(x) or x <= 0 for x in (opening, close, adj)):
            raise ValueError(f"Invalid price for {symbol} at {t}")
        rows.append(Session(Bar(symbol, datetime.fromtimestamp(t, NY), adj), opening * adj / close))
    return rows


def replay(series, spy, start, end, rule, cost_bps, *, passive_allocation=1.0):
    dates = [s.bar.timestamp.date() for s in spy]
    if dates != sorted(set(dates)) or any([r.bar.timestamp.date() for r in rows] != dates for rows in series.values()):
        raise ValueError("Expected unique sessions aligned with SPY")
    if start not in dates or end not in dates or dates.index(start) < 60 or start >= end:
        raise ValueError("Need both boundary sessions and 60 sessions of warm-up")
    if rule not in ("baseline", "filtered", "passive") or not 0 <= cost_bps < 10000:
        raise ValueError("Invalid rule or cost")
    if not 0 <= passive_allocation <= 1 or (rule != "passive" and passive_allocation != 1):
        raise ValueError("Partial starting allocation is only supported for passive holding")
    first, last = dates.index(start), dates.index(end)
    cash = dict.fromkeys(series, 1.0)
    shares = dict.fromkeys(series, 0.0)
    pending = {}
    bars = {s: [row.bar for row in rows] for s, rows in series.items()}
    fee = cost_bps / 10000
    peak, drawdown, fills = 1., 0., 0
    exposure = []
    for i in range(first, last + 1):
        for s, side in pending.items():
            opening = series[s][i].opening
            if side == "buy":
                budget = cash[s] * passive_allocation
                shares[s] = budget / (opening * (1 + fee))
                cash[s] -= budget
            else:
                cash[s] = shares[s] * opening * (1 - fee)
                shares[s] = 0.
            fills += 1
        pending.clear()
        invested = sum(shares[s] * bars[s][i].close for s in series)
        total = invested + sum(cash.values())
        equity = total / len(series)
        peak = max(peak, equity)
        drawdown = min(drawdown, equity / peak - 1)
        exposure.append(invested / total)
        if i == last:
            break
        market_ratio = spy[i].bar.close / spy[i-60].bar.close
        for s, prices in bars.items():
            if rule == "passive":
                if i == first and passive_allocation > 0:
                    pending[s] = "buy"
                continue
            side = moving_average_signal(prices[i-50:i+1]).action
            if side == "buy" and not shares[s]:
                if rule == "baseline" or prices[i].close / prices[i-60].close > market_ratio:
                    pending[s] = "buy"
            elif side == "sell" and shares[s]:
                pending[s] = "sell"
    return equity - 1, drawdown, mean(exposure), fills


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="Directory of Yahoo daily chart JSON files named SYMBOL.json")
    args = parser.parse_args()
    spy = load(args.directory, "SPY")
    for symbols in GROUPS:
        series = {s: load(args.directory, s) for s in symbols}
        for start, end in PERIODS:
            for cost in (5, 20):
                for rule in ("baseline", "filtered", "passive"):
                    gain, dd, exposure, fills = replay(series, spy, start, end, rule, cost)
                    print(f"{','.join(symbols)} {start} {end} {cost:2} {rule:8} "
                          f"net={gain:.2%} drawdown={dd:.2%} invested={exposure:.2%} fills={fills}")


if __name__ == "__main__":
    main()
