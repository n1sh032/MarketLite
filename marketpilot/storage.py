import json
import math
import sqlite3
from pathlib import Path
from threading import RLock
from typing import Any

TERMINAL_ORDER_STATUSES = frozenset({
    "filled", "canceled", "cancelled", "expired", "rejected", "replaced", "done_for_day",
})


class Store:
    def __init__(self, path: str | Path):
        self._lock = RLock()
        self.connection = sqlite3.connect(str(path), check_same_thread=False)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.executescript("""
        CREATE TABLE IF NOT EXISTS signals (id INTEGER PRIMARY KEY, symbol TEXT NOT NULL, action TEXT NOT NULL, timestamp TEXT NOT NULL, payload TEXT NOT NULL, UNIQUE(symbol,timestamp));
        CREATE TABLE IF NOT EXISTS orders (id INTEGER PRIMARY KEY, client_order_id TEXT UNIQUE NOT NULL, symbol TEXT NOT NULL, side TEXT NOT NULL, quantity INTEGER NOT NULL, status TEXT NOT NULL, broker_order_id TEXT, payload TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS order_decisions (
            client_order_id TEXT PRIMARY KEY, reference_close REAL NOT NULL, signal TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS forward_sessions (
            study TEXT, symbol TEXT, day TEXT, action TEXT, recorded_at TEXT, reference_close REAL,
            end_day TEXT, price_return REAL, PRIMARY KEY(study,symbol,day)
        );
        CREATE TABLE IF NOT EXISTS audit (id INTEGER PRIMARY KEY, event TEXT NOT NULL, details TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS daily_reports (day TEXT PRIMARY KEY, payload TEXT NOT NULL);
        """)
        self.connection.commit()

    def audit(self, event: str, details: dict[str, Any]) -> None:
        with self._lock:
            self.connection.execute("INSERT INTO audit(event,details) VALUES (?,?)", (event, json.dumps(details, default=str)))
            self.connection.commit()

    def set_pairing_digest(self, digest):
        with self._lock, self.connection:
            self.connection.execute(
                """INSERT OR REPLACE INTO settings(key,value)
                   VALUES('operator_pair', json_array(?,unixepoch()+120))""", (digest,))

    def consume_pairing_digest(self, digest):
        with self._lock, self.connection:
            return self.connection.execute(
                """DELETE FROM settings WHERE key='operator_pair'
                   AND json_extract(value,'$[0]')=? AND json_extract(value,'$[1]')>unixepoch()""",
                (digest,)).rowcount == 1

    def latest_event_at(self, event: str) -> str | None:
        with self._lock:
            row = self.connection.execute(
                "SELECT created_at FROM audit WHERE event=? ORDER BY id DESC LIMIT 1", (event,)
            ).fetchone()
        return row["created_at"] if row else None

    def emergency_stopped(self):
        with self._lock:
            row = self.connection.execute(
                """SELECT event FROM audit WHERE event IN ('emergency_stop','emergency_stop_cleared')
                   ORDER BY id DESC LIMIT 1"""
            ).fetchone()
        return bool(row and row["event"] == "emergency_stop")

    def daily_run_events(self, start, end):
        with self._lock:
            rows = self.connection.execute(
                """SELECT event, COUNT(*) AS count FROM audit WHERE created_at>=? AND created_at<?
                   AND event IN ('analysis_completed','scheduler_completed','scheduler_error',
                                 'analysis_error','scheduler_started') GROUP BY event""", (start, end)
            )
            return {row["event"]: row["count"] for row in rows}

    def save_daily_report(self, report):
        with self._lock, self.connection:
            self.connection.execute("INSERT OR REPLACE INTO daily_reports(day,payload) VALUES(?,?)",
                                    (report["day"], json.dumps(report, allow_nan=False)))

    def daily_report(self, day=None):
        with self._lock:
            row = self.connection.execute(
                "SELECT payload FROM daily_reports WHERE day=?" if day else
                "SELECT payload FROM daily_reports ORDER BY day DESC LIMIT 1", (day,) if day else ()
            ).fetchone()
        return json.loads(row["payload"]) if row else None

    def record_signal(self, signal: dict[str, Any]) -> None:
        with self._lock:
            self.connection.execute(
                """INSERT INTO signals(symbol,action,timestamp,payload) VALUES(?,?,?,?)
                   ON CONFLICT(symbol,timestamp) DO UPDATE SET
                   action=excluded.action, payload=excluded.payload
                   WHERE signals.payload != excluded.payload""",
                (signal["symbol"], signal["action"], signal["timestamp"], json.dumps(signal)),
            )
            self.connection.commit()

    def update_forward(self, study, signal, dates, timely, close, observed_at, outcomes):
        key = (study, signal.symbol)
        with self._lock, self.connection:
            row = self.connection.execute(
                "SELECT MIN(day) FROM forward_sessions WHERE study=? AND symbol=?", key
            ).fetchone()
            existing = {entry["day"]: entry for entry in self.connection.execute(
                """SELECT day, action, end_day FROM forward_sessions
                   WHERE study=? AND symbol=? AND day BETWEEN ? AND ?""",
                (*key, dates[0], dates[-1]),
            )}
            if timely and dates[-1] not in existing:
                self.connection.execute(
                    """INSERT OR IGNORE INTO forward_sessions
                       (study,symbol,day,action,recorded_at,reference_close) VALUES(?,?,?,?,?,?)""",
                    (*key, dates[-1], signal.action, observed_at, close),
                )
            if row[0] is None:
                return
            # Missing means a bar exists in the feed but no eligible signal was recorded that day.
            missed = [(*key, day) for day in dates if day not in existing and day >= row[0]
                      and (day < dates[-1] or not timely)]
            if missed:
                self.connection.executemany(
                    "INSERT OR IGNORE INTO forward_sessions(study,symbol,day) VALUES(?,?,?)", missed
                )
            scores = []
            for day, entry in existing.items():
                if entry["action"] is not None and entry["end_day"] is None and day in outcomes:
                    end_day, change = outcomes[day]
                    scores.append((end_day, change, *key, day))
            if scores:
                self.connection.executemany(
                    """UPDATE forward_sessions SET end_day=?, price_return=?
                       WHERE study=? AND symbol=? AND day=? AND action IS NOT NULL AND end_day IS NULL""",
                    scores,
                )

    def forward_summary(self, study):
        with self._lock:
            rows = self.connection.execute(
                """SELECT s.symbol, s.action, COUNT(*) AS sessions, COUNT(s.price_return) AS scored,
                          AVG(s.price_return) AS mean_return, MAX(s.day) AS latest,
                          COUNT(s.price_return - spy.price_return) AS matched_sessions,
                          AVG(s.price_return - spy.price_return) AS mean_excess_return
                   FROM forward_sessions AS s
                   LEFT JOIN forward_sessions AS spy
                     ON spy.study=s.study AND spy.symbol='SPY' AND s.symbol!='SPY'
                    AND spy.day=s.day AND spy.end_day=s.end_day
                   WHERE s.study=? GROUP BY s.symbol,s.action ORDER BY s.symbol,s.action""",
                (study,),
            ).fetchall()
        return [dict(row) for row in rows]

    def record_order(self, client_order_id: str, symbol: str, side: str, quantity: int,
                     status: str, broker_order_id: str | None = None, payload: dict[str, Any] | None = None) -> None:
        with self._lock:
            self.connection.execute("INSERT INTO orders(client_order_id,symbol,side,quantity,status,broker_order_id,payload) VALUES(?,?,?,?,?,?,?) ON CONFLICT(client_order_id) DO UPDATE SET status=excluded.status, broker_order_id=COALESCE(excluded.broker_order_id,orders.broker_order_id), payload=excluded.payload", (client_order_id,symbol,side,quantity,status,broker_order_id,json.dumps(payload or {})))
            self.connection.commit()

    def reserve_order(self, client_id, symbol, side, quantity, reference_close, signal):
        """Commit an immutable decision and its intent together before contacting the broker."""
        with self._lock, self.connection:
            inserted = self.connection.execute(
                """INSERT INTO orders(client_order_id,symbol,side,quantity,status,payload)
                   VALUES(?,?,?,?,'submitting','{}') ON CONFLICT(client_order_id) DO NOTHING""",
                (client_id, symbol, side, quantity),
            )
            if inserted.rowcount == 0:
                return False
            self.connection.execute("INSERT INTO order_decisions VALUES(?,?,?)",
                                    (client_id, reference_close, json.dumps(signal, allow_nan=False)))
            return True

    def execution_ledger(self, limit=30):
        with self._lock:
            rows = self.connection.execute(
                """SELECT o.client_order_id, o.symbol, o.side, o.quantity, o.status, o.payload,
                          d.reference_close, d.signal FROM orders o
                   LEFT JOIN order_decisions d USING(client_order_id) ORDER BY o.id DESC LIMIT ?""",
                (limit,),
            ).fetchall()
        ledger = []
        for row in rows:
            item = dict(row)
            broker = json.loads(item.pop("payload"))
            item["signal"] = json.loads(item["signal"]) if item["signal"] else None
            item["fill_price"] = item["filled_quantity"] = item["adverse_bps"] = None
            try:
                price = float(broker.get("filled_avg_price"))
                qty = float(broker.get("filled_qty"))
            except (TypeError, ValueError, OverflowError):
                price = qty = 0
            if math.isfinite(price) and price > 0 and math.isfinite(qty) and qty > 0:
                item.update(fill_price=price, filled_quantity=qty)
                close = item["reference_close"]
                if close:
                    direction = 1 if item["side"] == "buy" else -1
                    item["adverse_bps"] = direction * (price / close - 1) * 10000
            ledger.append(item)
        return ledger

    def has_order(self, client_order_id: str) -> bool:
        with self._lock:
            return self.connection.execute("SELECT 1 FROM orders WHERE client_order_id=?", (client_order_id,)).fetchone() is not None

    def reconciliation_rows(self):
        with self._lock:
            cursor = self.connection.execute(
                """SELECT client_order_id,symbol,side,status,broker_order_id,
                          json_extract(payload,'$.filled_qty') AS filled_qty,
                          json_extract(payload,'$.filled_at') AS filled_at
                   FROM orders""")
            try:
                yield from cursor
            finally:
                cursor.close()

    def pending_buy_symbols(self) -> set[str]:
        statuses = tuple(TERMINAL_ORDER_STATUSES)
        marks = ",".join("?" for _ in statuses)
        with self._lock:
            rows = self.connection.execute(
                f"SELECT DISTINCT symbol FROM orders WHERE side='buy' AND LOWER(status) NOT IN ({marks})",
                statuses,
            )
            return {row["symbol"] for row in rows}

    def has_open_order(self, symbol: str) -> bool:
        statuses = tuple(TERMINAL_ORDER_STATUSES)
        placeholders = ",".join("?" for _ in statuses)
        query = f"SELECT 1 FROM orders WHERE UPPER(symbol)=? AND LOWER(status) NOT IN ({placeholders}) LIMIT 1"
        with self._lock:
            return self.connection.execute(query, (symbol.upper(), *statuses)).fetchone() is not None

    def unresolved_order_ids(self) -> set[str]:
        statuses = tuple(TERMINAL_ORDER_STATUSES)
        marks = ",".join("?" for _ in statuses)
        with self._lock:
            rows = self.connection.execute(
                f"SELECT client_order_id FROM orders WHERE LOWER(status) NOT IN ({marks})", statuses
            )
            return {row["client_order_id"] for row in rows}

    def reconcile_orders(self, broker_orders: list[dict[str, Any]]) -> int:
        """Refresh locally recorded intents from matching broker order IDs."""
        by_client_id = {order.get("client_order_id"): order for order in broker_orders if order.get("client_order_id")}
        updated = 0
        with self._lock:
            for client_id, order in by_client_id.items():
                row = self.connection.execute(
                    "SELECT status, broker_order_id, payload FROM orders WHERE client_order_id=?", (client_id,)
                ).fetchone()
                if row is None:
                    continue
                status = str(order.get("status", "unknown"))
                broker_id = order.get("id") or row["broker_order_id"]
                if status == row["status"] and broker_id == row["broker_order_id"] and json.loads(row["payload"]) == order:
                    continue
                self.connection.execute(
                    "UPDATE orders SET status=?, broker_order_id=?, payload=? WHERE client_order_id=?",
                    (status, broker_id, json.dumps(order), client_id),
                )
                updated += 1
            self.connection.commit()
        return updated

    def rows(self, table: str, limit: int = 100) -> list[dict[str, Any]]:
        if table not in {"signals", "orders", "audit"}: raise ValueError("Unsupported table")
        with self._lock:
            return [dict(row) for row in self.connection.execute(f"SELECT * FROM {table} ORDER BY id DESC LIMIT ?", (limit,))]

    def signals(self, limit: int = 100) -> list[dict[str, Any]]:
        decoded = []
        for row in self.rows("signals", limit):
            try:
                decoded.append(json.loads(row["payload"]))
            except (KeyError, TypeError, json.JSONDecodeError):
                decoded.append(row)
        return decoded

    def close(self) -> None:
        with self._lock:
            self.connection.close()
