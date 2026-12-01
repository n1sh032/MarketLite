"""Compare independent yearly crossover trials with a prior-year stock allocation."""
import argparse
from pathlib import Path

from .relative_strength import GROUPS, load, replay


def compare(series, spy, year, cost):
    dates = [row.bar.timestamp.date() for row in spy]
    prior = [day for day in dates if day.year == year - 1]
    current = [day for day in dates if day.year == year]
    if len(prior) < 240 or prior[0].month != 1 or prior[-1].month != 12 or not current:
        raise ValueError("A full calibration year and evaluation sessions are required")
    _, _, allocation, _ = replay(series, spy, prior[0], prior[-1], "baseline", cost)
    baseline = replay(series, spy, current[0], current[-1], "baseline", cost)
    passive = replay(series, spy, current[0], current[-1], "passive", cost,
                     passive_allocation=allocation)
    return allocation, baseline, passive


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    spy = load(args.directory, "SPY")
    for symbols in GROUPS:
        series = {s: load(args.directory, s) for s in symbols}
        for cost in (5, 20):
            print(",".join(symbols), cost, "bps | year target crossover benchmark delta DD_cross DD_bench exposure_cross exposure_bench")
            for year in (*range(2005, 2010), *range(2021, 2027)):
                allocation, base, passive = compare(series, spy, year, cost)
                metrics = [allocation, base[0], passive[0], base[0]-passive[0],
                           base[1], passive[1], base[2], passive[2]]
                print(year, *(f"{v:.2%}" for v in metrics))


if __name__ == "__main__":
    main()
