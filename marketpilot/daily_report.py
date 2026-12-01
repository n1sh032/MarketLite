"""End-of-day checks for the local desk and its connected paper account."""
from collections import Counter
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation

from .broker import BrokerError
from .scheduler import NEW_YORK


def number(value):
    result = Decimal(str(value))
    if not result.is_finite():
        raise ValueError("Non-finite broker quantity or price")
    return result


def collect(store, broker, reconcile, now=None):
    now = (now or datetime.now(timezone.utc)).astimezone(NEW_YORK)
    start = datetime.combine(now.date(), time.min, NEW_YORK).astimezone(timezone.utc)
    end = datetime.combine(now.date() + timedelta(days=1), time.min, NEW_YORK).astimezone(timezone.utc)
    events = store.daily_run_events(start.strftime("%Y-%m-%d %H:%M:%S"), end.strftime("%Y-%m-%d %H:%M:%S"))
    report = dict(day=now.date().isoformat(), checked_at=now.isoformat(), runs=events)
    try:
        account, positions, orders = reconcile()
        activities = broker.fills_between(start - timedelta(microseconds=1), end)
        issues = []
        seen = {order.get("client_order_id") for order in orders}
        for client_id in sorted(store.unresolved_order_ids() - seen):
            issues.append(f"Broker could not confirm local order {client_id}")
        missing = {cid for cid in seen if cid and cid.startswith("mp-")}
        activity_orders = {a["order_id"] for a in activities}
        by_id = {}
        expected, actual = Counter(), Counter()
        quantities, closed_today = {}, set()
        for row in store.reconciliation_rows():
            missing.discard(row["client_order_id"])
            if row["broker_order_id"] in activity_orders:
                by_id[row["broker_order_id"]] = row
            if row["filled_at"]:
                stamp = datetime.fromisoformat(row["filled_at"])
                if stamp.tzinfo is None:
                    raise ValueError("Order fill lacks timezone")
                if start <= stamp < end:
                    closed_today.add(row["broker_order_id"])
            qty = row["filled_qty"]
            if qty is None:
                if row["status"] in {"filled", "partially_filled"}:
                    issues.append(f"Missing filled quantity for {row['client_order_id']}")
                continue
            quantity = number(qty)
            if row["broker_order_id"] in activity_orders:
                quantities[row["broker_order_id"]] = quantity
            expected[row["symbol"]] += quantity if row["side"] == "buy" else -quantity
        for client_id in sorted(missing):
            issues.append(f"Broker has a MarketPilot order missing locally: {client_id}")
        for p in positions:
            actual[p["symbol"]] += number(p["qty"])
        for symbol in sorted(expected.keys() | actual.keys()):
            if actual[symbol] != expected[symbol]:
                issues.append(f"{symbol}: local net fills {expected[symbol]}, broker position {actual[symbol]}")
        fills, cumulative = [], {}
        for activity in activities:
            stamp = datetime.fromisoformat(activity["transaction_time"])
            if stamp.tzinfo is None:
                raise ValueError("Fill lacks timezone")
            if not start <= stamp < end:
                continue
            row = by_id.get(activity["order_id"])
            if row is None or (row["symbol"], row["side"]) != (activity["symbol"], activity["side"]):
                issues.append(f"Unmatched broker fill {activity['id']}")
            else:
                order_id = activity["order_id"]
                cumulative[order_id] = max(cumulative.get(order_id, 0), number(activity["cum_qty"]))
            fills.append(dict(symbol=activity["symbol"], side=activity["side"],
                              qty=str(number(activity["qty"])), price=str(number(activity["price"])),
                              time=stamp.isoformat()))
        for order_id, quantity in cumulative.items():
            if quantities.get(order_id) != quantity:
                issues.append(f"Local filled quantity differs from fill activity for {by_id[order_id]['client_order_id']}")
        for order_id in closed_today - cumulative.keys():
            issues.append("Local order marked filled today has no matching broker activity")
        report.update(status="review needed" if issues else "matched", issues=issues, fills=fills,
                      broker_cash=str(number(account["cash"])), broker_positions={k:str(v) for k,v in actual.items()})
    except (BrokerError, ValueError, InvalidOperation, TypeError, KeyError) as exc:
        report.update(status="unavailable", error=str(exc) if isinstance(exc, BrokerError)
                      else "Incomplete broker or local execution data")
        prior = store.daily_report(report["day"])
        if prior:
            snapshot = prior.get("last_successful_check") if prior["status"] == "unavailable" else prior
            if snapshot:
                report["last_successful_check"] = snapshot
    store.save_daily_report(report)
    return report
