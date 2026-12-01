# Frozen relative-strength entry experiment

The baseline buys a 20/50 simple moving-average crossover and exits on the opposite crossover. The candidate also requires the stock's trailing 60-session adjusted close return to exceed SPY's over the same dates. A rejected buy expires. Both rules begin in cash and trade at the following session's open.

Before collecting results, fix the original group to AAPL and MSFT and the additional group to JPM, XOM, JNJ, WMT, KO and CAT. These are deliberately selected established US companies across several industries. The selection has survivorship bias. Evaluate 2004–2009 (earlier dates outside the project's published studies) and January 2021–November 2026 separately, with at least 60 prior sessions for warm-up. SPY supplies the filter benchmark.

Use Yahoo historical daily prices for both periods, including dividends via adjusted prices. Adjust the opening price by the same session's adjusted-to-raw closing-price ratio for return accounting. Use one initially equal-funded sleeve per stock, long or cash, with no leverage, interest or transfers between sleeves. Charge 5 basis points per side and repeat at 20. Mark remaining positions to the last close. Compare cumulative net return, maximum daily-close drawdown, exposure, fill counts and passive holding.

The primary test is higher net portfolio return in the additional-stock group in both periods, still higher at stressed costs, with no deeper maximum drawdown at base costs. This is a research screen for further paper testing. Keep the running paper rule frozen during the experiment.

## Results

Cumulative net returns and maximum daily-close drawdowns below assume five basis points per fill.

| Stocks | Period | Baseline return | Filter return | Buy and hold | Baseline drawdown | Filter drawdown |
|---|---|---:|---:|---:|---:|---:|
| AAPL, MSFT | 2004–2009 | 555.76% | 245.47% | 949.92% | −40.27% | −44.80% |
| AAPL, MSFT | 2021–Nov 2026 | 23.38% | 36.17% | 159.25% | −33.80% | −22.29% |
| Six additional stocks | 2004–2009 | 8.44% | 13.67% | 44.62% | −21.31% | −12.20% |
| Six additional stocks | 2021–Nov 2026 | 58.60% | 31.76% | 206.54% | −13.54% | −8.20% |

The filter failed the primary return criterion in the later six-stock period. Increasing costs to 20 basis points per side preserved that ordering (51.66% baseline, 29.57% filtered). At base costs in that period the filter cut fills from 185 to 69 and average invested capital from 59.55% to 27.43%. It experienced a shallower decline while carrying less stock exposure. These simulations do not isolate stock selection from exposure or establish future performance.

To reproduce, download each symbol's Yahoo daily chart JSON to a directory as `SYMBOL.json`, including adjusted closes. The chart endpoint parameters for this run were `period1=1041379200&period2=1796083200&interval=1d`. Run `python -m marketpilot.relative_strength DIRECTORY`. Historical price adjustments may be revised. The test uses fractional long positions, zero interest on cash, and simulated opening fills. The selected stocks survived both periods. The local desk trades one-share paper orders.

## Crossover versus a stock-and-cash benchmark

Run `python -m marketpilot.cash_benchmark DIRECTORY` on the same data. Each calendar-year trial starts flat. The passive portfolio buys the same stocks at the second session's open, using the fraction of capital the original crossover invested on average the preceding year. Remaining cash earns zero. After entry the weights drift. Both portfolios use the same cost per fill. This procedure fixes the benchmark allocation before the evaluation year. Actual exposure, volatility and drawdowns can differ. The first comparison starts in 2005 to allow a full calibration year after warm-up. The 2026 trial ends November 30.

| Stock group | Period | Years the crossover beat the benchmark at 5 bps per fill | At 20 bps |
|---|---|---:|---:|
| AAPL, MSFT | 2005–2009 | 4 of 5 | 4 of 5 |
| Six additional stocks | 2005–2009 | 2 of 5 | 2 of 5 |
| AAPL, MSFT | 2021–Nov 2026 | 2 of 6 | 2 of 6 |
| Six additional stocks | 2021–Nov 2026 | 1 of 6 | 1 of 6 |

For the six-stock group the 2026 crossover returned 2.86% versus 13.06% for the benchmark at base cost. Average invested capital was 44.03% versus 68.37%. The crossover won during 2008 and the 2009 rebound, but this comparison does not establish a consistent timing advantage. These years and stocks have already been examined.
