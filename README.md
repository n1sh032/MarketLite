# MarketPilot

MarketPilot is a local-first research dashboard for explainable US stock signals and paper account monitoring. It is an educational project; signals are not predictions or investment advice, and no strategy is claimed to make money.

## Run locally

Requires Python 3.11 or newer.

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[test]"
if (!(Test-Path -LiteralPath .env)) { Copy-Item .env.example .env }
.\.venv\Scripts\python.exe -m uvicorn marketpilot.app:app --host 127.0.0.1 --port 8000
```

In a second terminal run `.\.venv\Scripts\python.exe -m marketpilot.pair --port 8000`.
This opens the operator desk in your default browser. The link expires after
two minutes and can be used once. The HttpOnly browser session expires after
eight hours, a server restart, or the next successful pairing. Use the port
shown by your running server. Local OS account access is the trust boundary.
Run tests with `.\.venv\Scripts\python.exe -m pytest`.

Windows installations with `%LOCALAPPDATA%\MarketPilot\settings.dpapi` use
Windows user-protected settings and resolve relative database paths in that
directory. A development checkout without protected settings uses its local
`.env`. Use a separate OS account for untrusted software.

For a first-time demo, leave both key fields blank and select **Run analysis**.
Check that the data source says **Illustrative demo** and that the dashboard
shows a dated signal for each configured symbol. To start a connected paper
trial, stop the server, set both paper keys in `.env`, and set
`MARKETPILOT_DATABASE=marketpilot-paper.sqlite3` to keep the demo data separate.
Restart the server, check for **Alpaca IEX**, then use **Check now** under
**Daily paper reconciliation**. A hold signal is a normal outcome. The
collector needs the server running and the laptop awake at the scheduled time.

## Modes

### Optional cloud collection

The private collector requests hourly attempts at 15 minutes past the hour
from 20:15 UTC on weekdays through 04:15 UTC the next day. Each runner checks
the actual New York time and skips scheduled data requests before 16:00,
on weekends, and once all three observations for the day are saved.
Eligible runs read AAPL, MSFT and SPY from Alpaca IEX. A manual check can show
the most recent completed bars. Only a same-date check after 16:00 New York
time qualifies for the forward study. Repeated checks preserve the first
observation. Results are committed in the private repository under `results/`.

The deployment workflow template is `deploy/private-collector.yml`. In the
private deployment it lives at `.github/workflows/collect.yml` alongside the
reviewed collector modules. The two Alpaca paper credentials are repository
secrets. The cloud job calls the market-data endpoint only.

To view the results on another PC, clone your private collector repository
as `.marketpilot-cloud` inside the local MarketLite checkout using the GitHub
account that owns it. Restart the dashboard. Its **Cloud signal collection**
panel fetches the saved results on startup and every five minutes while open.
Cloud observations are kept separate from the local broker and order ledger.

### Local paper account

By default MarketPilot runs without credentials using deterministic illustrative daily bars and a simulated $100,000 account. The dashboard labels these values as demo data; they are not exchange data or a real account balance. The demo broker has no order submission method.

To connect a paper account, set `ALPACA_PAPER_API_KEY` and `ALPACA_PAPER_API_SECRET` in the process environment. They are placeholders in `.env.example`; never commit real values. The trading adapter hard-codes Alpaca's `https://paper-api.alpaca.markets` origin and rejects incomplete credentials. It fetches daily bars from Alpaca's market data API using the IEX feed and includes the current New York date only after 16:00 local time, and skips it beforehand to avoid using an incomplete daily bar. Read-only account/position/order reconciliation runs at startup. Failures block order submission.

Paper order submission is disabled unless `MARKETPILOT_PAPER_ORDERS_ENABLED=true` is explicitly configured. The API additionally requires a confirmed paper-order request. The dashboard's Run Analysis button only calculates and stores signals; it never submits orders. A separate **Submit paper orders** control appears only when paper orders are enabled and the broker is reconciled. It asks for confirmation and submits at most one share per eligible signal, subject to the same risk checks. The app does not accept a configurable broker URL, and there is no live trading mode.

Paper execution is simulated and does not reproduce live fills, liquidity, market impact, or queue position. API keys are not stored by MarketPilot; provide them through environment variables. Do not share the localhost service with untrusted users.

## Strategy and controls

The example strategy is a 20-day/50-day simple moving-average crossover on completed daily close prices. It reports buy, sell, or hold, both averages, parameters, timestamp, and a short reason. It emits hold until enough bars exist. Strategy code has no broker dependency.

Risk assessment is a separate required function and checks symbol allow-list, quantity, notional, position count, allocation, daily loss, stale data, and duplicate orders. Risk decisions and control actions are written to SQLite. SQLite uses WAL mode; `marketpilot.sqlite3` is local state and is excluded from Git. Analysis is idempotent by symbol and input timestamp. The dashboard restores the last successful run and data-refresh times from the audit log after restart. A unique client order ID and broker order lookup help prevent duplicate submissions after a restart. Ambiguous order timeouts are never retried blindly.

Configuration lives in the ignored local `.env` file or process environment. `MARKETPILOT_MODE` must be `paper`; `MARKETPILOT_SYMBOLS` sets the allow-listed universe; `MARKETPILOT_PAPER_ORDERS_ENABLED` defaults to false. The `MARKETPILOT_MAX_ORDER_QUANTITY`, `MARKETPILOT_MAX_ORDER_NOTIONAL`, `MARKETPILOT_MAX_OPEN_POSITIONS`, `MARKETPILOT_MAX_SYMBOL_ALLOCATION`, `MARKETPILOT_MAX_DAILY_LOSS`, and `MARKETPILOT_MAX_DATA_AGE_DAYS` values configure the independent risk limits. Invalid or non-finite limits fail at startup.

## Project layout

- `data.py`: demo bars and stale/completeness validation
- `strategy.py`: pure moving-average signal calculation
- `risk.py`: independent order approval decision
- `broker.py`: demo and fixed-origin Alpaca paper adapters
- `portfolio.py`: gross exposure from broker position values
- `scheduler.py`: weekday scheduling in New York time
- `storage.py`: SQLite signals, order intents, broker reconciliation, and audit events
- `app.py`: FastAPI endpoints, reconciliation, and lifecycle
- `static/`: responsive local dashboard
- `tests/`: focused strategy, risk, and storage tests

## Current limits

The dashboard uses polling rather than a streaming feed. An in-process scheduler runs analysis at 16:15 America/New_York on weekdays; it does not submit orders. It does not yet load an exchange holiday calendar, so a holiday run may reuse the latest available completed bar. You can also use Run Analysis manually. The initial version supports daily bars and a small configured universe. Account and positions are refreshed from Alpaca when the dashboard loads; broker responses refresh any matching local order intents. No account identifiers or secrets are displayed or persisted. Workflow tests use a simulated broker. They cover interruption during a portfolio read, broker rejection, a lost acknowledgment, and recovery from a reopened database. Before enabling paper orders, inspect the paper account and API permissions and validate reconciliation against that paper account. There is no live trading capability.


## Troubleshooting

Start one Uvicorn worker on localhost. Each process owns a scheduler and run lock.
SQLite creates its tables on first startup. Use a separate database for a different
paper account or for switching between demo and paper research.

If a run reports stale or missing prices, check the input date, IEX data permissions,
and the configured symbols. On holidays the latest completed close may be from the
previous trading day. The prototype does not use an exchange holiday calendar.

After an uncertain submission, inspect the order by client order ID in the paper
broker and refresh the dashboard. Reconciliation checks the latest 100 broker
orders and looks up missing unresolved intents by client order ID. An unmatched local intent continues to block new orders for that symbol.
Emergency stop prevents further dispatches. Orders already dispatched remain at
the broker. The stop survives restarts with the same database. Use **Clear
emergency stop** on the dashboard and confirm to allow future runs.

The daily paper reconciliation runs after each scheduled analysis attempt while
MarketPilot is running. Use **Check now** for an intraday snapshot, including
while stopped. Each New York date has a saved report at
`/api/daily-report/YYYY-MM-DD`. The report lists completed analyses, scheduled
run evidence, broker fill activities, and differences between cumulative local
fills and current broker share quantities. Outside trades or pre-existing
positions can legitimately cause differences. Cash is the broker-reported
balance. MarketPilot has no independent cash ledger. A failed check is labeled
unavailable and preserves the previous successful snapshot for that date.

Check the collector's local audit history while the server runs:

```powershell
python -m marketpilot.collector_health marketpilot-paper.sqlite3
```

Pass the SQLite file used by the running process. The command opens it read-only.
It shows the latest weekday slot, scheduler evidence, observations recorded for
that date and the last successful analysis. A completed manual run does not
prove the scheduler fired. Older running versions begin writing explicit
scheduler start and completion events after their next restart. The report
describes recorded history and cannot establish current process liveness.
