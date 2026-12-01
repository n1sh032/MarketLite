from __future__ import annotations

import asyncio
from hashlib import sha256
import secrets
from time import monotonic
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .broker import AlpacaPaperBroker, BrokerError, DemoBroker
from .config import load_settings
from .data import demo_bars, validate_bars
from .daily_report import collect
from .cloud_sync import sync_cloud
from .forward import STUDY, observe
from .portfolio import gross_exposure
from .risk import RiskLimits, assess_order
from .storage import Store, TERMINAL_ORDER_STATUSES
from .scheduler import next_run, run_daily
from .strategy import moving_average_signal

settings = load_settings()
store = Store(settings.database)
broker = AlpacaPaperBroker(settings.alpaca_key, settings.alpaca_secret) if settings.alpaca_key and settings.alpaca_secret else DemoBroker()
risk_limits = RiskLimits(
    allowed_symbols=frozenset(settings.symbols),
    max_quantity=settings.max_order_quantity,
    max_notional=settings.max_order_notional,
    max_positions=settings.max_open_positions,
    max_symbol_allocation=settings.max_symbol_allocation,
    max_daily_loss=settings.max_daily_loss,
)
last_successful_run = store.latest_event_at("analysis_completed")
if last_successful_run:
    restored_time = datetime.fromisoformat(last_successful_run)
    if restored_time.tzinfo is None:
        restored_time = restored_time.replace(tzinfo=timezone.utc)
    last_successful_run = restored_time.isoformat()
state = {"status": "stopped", "paused": False, "emergency_stop": store.emergency_stopped(),
         "last_data_refresh": last_successful_run, "last_run": last_successful_run,
         "last_error": None, "broker_error": None,
         "reconciled": isinstance(broker, DemoBroker)}
run_lock = asyncio.Lock()


def reconcile_paper_state():
    account = broker.account()
    positions = broker.positions()
    orders = broker.orders()
    if not isinstance(broker, DemoBroker):
        recent_ids = {order.get("client_order_id") for order in orders}
        for client_id in sorted(store.unresolved_order_ids() - recent_ids):
            recovered = broker.order_by_client_id(client_id)
            if recovered is not None:
                orders.append(recovered)
        refreshed = store.reconcile_orders(orders)
        if refreshed or not state["reconciled"]:
            store.audit("broker_reconciled", {"mode": "paper", "orders_refreshed": refreshed})
    state["reconciled"] = True
    state["broker_error"] = None
    return account, positions, orders


@asynccontextmanager
async def lifespan(app: FastAPI):
    store.audit("paper_trading_started", {
        "mode": "Paper Trading", "demo": isinstance(broker, DemoBroker),
        "symbols": settings.symbols, "paper_orders_enabled": settings.paper_orders_enabled,
        "max_quantity": risk_limits.max_quantity, "max_notional": risk_limits.max_notional,
        "max_positions": risk_limits.max_positions, "max_daily_loss": risk_limits.max_daily_loss,
        "max_symbol_allocation": risk_limits.max_symbol_allocation,
        "max_data_age_days": settings.max_data_age_days,
    })
    if not isinstance(broker, DemoBroker):
        try:
            reconcile_paper_state()
        except BrokerError as exc:
            state["broker_error"] = str(exc)
            state["reconciled"] = False
    scheduler_task = asyncio.create_task(run_daily(scheduled_analysis), name="marketpilot-daily-analysis")
    cloud_checkout = Path(".marketpilot-cloud")
    cloud_task = None
    if (cloud_checkout / ".git").is_dir():
        state["cloud"] = {"online": False, "report": None}
        cloud_task = asyncio.create_task(sync_cloud(cloud_checkout, state))
    state["next_scheduled_run"] = next_run().isoformat()
    try:
        yield
    finally:
        scheduler_task.cancel()
        if cloud_task:
            cloud_task.cancel()
            await asyncio.gather(cloud_task, return_exceptions=True)
        try:
            await scheduler_task
        except asyncio.CancelledError:
            pass
        broker.close()
        store.close()


app = FastAPI(title="MarketPilot", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")


app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])


@app.middleware("http")
async def protect_browser_controls(request: Request, call_next):
    if request.method == "POST":
        origin = request.headers.get("origin")
        if origin and origin != str(request.base_url).rstrip("/"):
            return JSONResponse({"detail": "Open controls from the local dashboard"}, status_code=403)
        if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
            return JSONResponse({"detail": "Controls require JSON"}, status_code=415)
        length = request.headers.get("content-length", "")
        if request.headers.get("transfer-encoding") or not length.isdecimal() or len(length) > 4 or int(length) > 1024:
            return JSONResponse({"detail": "Controls require a small JSON body"}, status_code=413)
    if request.url.path.startswith("/api/") and request.url.path != "/api/pair":
        cookie = request.cookies.get("marketpilot_operator", "")
        if monotonic() >= session_until or not secrets.compare_digest(cookie.encode(), session_token):
            return JSONResponse({"detail": "Open the desk with the local MarketPilot pairing command"}, status_code=401)
    response = await call_next(request)
    response.headers.update({"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                             "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY",
                             "Content-Security-Policy": "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"})
    return response


class ControlRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)


class PairRequest(ControlRequest):
    token: str = Field(min_length=43, max_length=43)


session_token = b""
session_until = 0.0


@app.post("/api/pair")
async def pair(request: PairRequest):
    global session_token, session_until
    if not store.consume_pairing_digest(sha256(request.token.encode()).hexdigest()):
        raise HTTPException(403, "Pairing link expired or already used")
    token = secrets.token_urlsafe(32)
    session_token, session_until = token.encode(), monotonic() + 8 * 3600
    response = JSONResponse({"paired": True})
    response.set_cookie("marketpilot_operator", token, httponly=True, samesite="strict",
                        path="/api", max_age=8 * 3600)
    return response


class RunRequest(ControlRequest):
    submit_paper_orders: bool = False
    confirmed: bool = False


@app.get("/")
def home():
    return FileResponse(Path(__file__).parent / "static" / "index.html")


def order_summary(order):
    fields = ("symbol", "side", "qty", "quantity", "status", "submitted_at", "created_at",
              "filled_qty", "filled_avg_price", "client_order_id", "id")
    return {field: order[field] for field in fields if field in order}


@app.get("/api/dashboard")
def dashboard():
    try:
        account, positions, orders = reconcile_paper_state()
    except BrokerError as exc:
        state["broker_error"] = str(exc)
        state["reconciled"] = isinstance(broker, DemoBroker)
        account, positions, orders = None, [], store.rows("orders")
    local_orders = store.rows("orders")
    known = {o.get("client_order_id") for o in orders} if isinstance(orders, list) else set()
    visible_orders = orders + [o for o in local_orders if o.get("client_order_id") not in known] if isinstance(orders, list) else local_orders
    exposure = gross_exposure(positions) if account is not None else None
    if account is not None:
        account = {key: account.get(key) for key in ("equity", "cash", "currency", "status")}
    return {"paper": True, "demo": isinstance(broker, DemoBroker), "demo_label": getattr(broker, "label", None),
            "paper_orders_enabled": settings.paper_orders_enabled,
            "account": account, "positions": [{k:p.get(k) for k in ("symbol","qty","market_value")} for p in positions],
            "signals": store.signals(), "orders": [order_summary(order) for order in visible_orders],
            "exposure": exposure, "execution_ledger": store.execution_ledger(),
            "forward_study": store.forward_summary(STUDY),
            "daily_report": store.daily_report(),
            "audit": store.rows("audit", 30), "symbols": settings.symbols,
            "limits": {"max_quantity": risk_limits.max_quantity,
                       "max_notional": risk_limits.max_notional,
                       "max_positions": risk_limits.max_positions,
                       "max_symbol_allocation": risk_limits.max_symbol_allocation,
                       "max_daily_loss": risk_limits.max_daily_loss,
                       "max_data_age_days": settings.max_data_age_days},
            "state": state}


def check_run_allowed(request: RunRequest):
    if state["paused"] or state["emergency_stop"]:
        raise HTTPException(409, "Analysis is paused or emergency stop is active")
    if request.submit_paper_orders and (not request.confirmed or not settings.paper_orders_enabled):
        raise HTTPException(403, "Paper orders require explicit confirmation and MARKETPILOT_PAPER_ORDERS_ENABLED=true")
    if request.submit_paper_orders and (isinstance(broker, DemoBroker) or not state["reconciled"]):
        raise HTTPException(503, "Paper broker is not reconciled; order submission is disabled")


@app.post("/api/run")
async def run_analysis(request: RunRequest):
    async with run_lock:
        check_run_allowed(request)
        state["status"] = "running"
        state["last_error"] = None
        results = []
        try:
            for symbol in settings.symbols:
                check_run_allowed(request)
                bars = demo_bars(symbol) if isinstance(broker, DemoBroker) else await asyncio.to_thread(broker.daily_bars, symbol)
                validate_bars(bars, max_age_days=settings.max_data_age_days)
                signal = moving_average_signal(bars)
                payload = {**signal.__dict__, "timestamp": signal.timestamp.isoformat(), "data_source": "illustrative demo bars" if isinstance(broker, DemoBroker) else "Alpaca IEX daily bars"}
                store.record_signal(payload)
                if not isinstance(broker, DemoBroker):
                    observe(store, signal, bars)
                item = {**payload, "risk": None, "order": None}
                if request.submit_paper_orders and signal.action in {"buy", "sell"}:
                    account = await asyncio.to_thread(broker.account)
                    positions = await asyncio.to_thread(broker.positions)
                    existing = await asyncio.to_thread(broker.orders)
                    qty = 1
                    position = next((p for p in positions if p.get("symbol") == symbol), None)
                    market_value = abs(float(position.get("market_value", 0))) if position else 0.0
                    if "equity" not in account or "last_equity" not in account:
                        raise ValueError("Broker account equity is incomplete; refusing paper order")
                    daily_pnl = float(account["equity"]) - float(account["last_equity"])
                    client_id = f"mp-{symbol}-{signal.timestamp:%Y%m%d}-{signal.action}"
                    occupied = {p["symbol"] for p in positions} | store.pending_buy_symbols()
                    occupied.update(
                        order["symbol"] for order in existing
                        if order.get("side") == "buy"
                        and order.get("status") not in TERMINAL_ORDER_STATUSES
                    )
                    active_broker_order = any(
                        str(order.get("symbol", "")).upper() == symbol
                        and str(order.get("status", "unknown")).lower() not in TERMINAL_ORDER_STATUSES
                        for order in existing
                    )
                    duplicate = (store.has_order(client_id) or store.has_open_order(symbol) or active_broker_order
                                 or any(o.get("client_order_id") == client_id for o in existing))
                    decision = assess_order(symbol=symbol, side=signal.action, quantity=qty, price=bars[-1].close,
                        limits=risk_limits, open_positions=len(occupied), current_symbol_value=market_value,
                        equity=float(account["equity"]), daily_pnl=daily_pnl, duplicate=duplicate,
                        held_quantity=int(float(position.get("qty", 0))) if position else 0)
                    item["risk"] = {"approved": decision.approved, "reasons": decision.reasons}
                    store.audit("risk_decision", {"symbol":symbol,"approved":decision.approved,"reasons":decision.reasons})
                    if decision.approved:
                        check_run_allowed(request)
                        if not store.reserve_order(client_id, symbol, signal.action, qty, bars[-1].close, payload):
                            item["risk"] = {"approved": False, "reasons": ["Order intent already reserved"]}
                            store.audit("duplicate_intent_blocked", {"client_order_id": client_id})
                            results.append(item)
                            continue
                        try:
                            order = await asyncio.to_thread(
                                broker.submit_order, symbol=symbol, side=signal.action,
                                quantity=qty, client_order_id=client_id,
                            )
                            store.record_order(client_id,symbol,signal.action,qty,str(order.get("status","accepted")),str(order.get("id","")),order)
                            item["order"] = order_summary(order)
                        except BrokerError as exc:
                            if not exc.uncertain:
                                store.record_order(client_id, symbol, signal.action, qty, "rejected", payload={"error": str(exc)})
                            store.audit("order_uncertain_or_rejected", {"client_order_id":client_id,"message":str(exc)})
                            state["last_error"] = str(exc)
                results.append(item)
            state["last_run"] = datetime.now(timezone.utc).isoformat()
            state["last_data_refresh"] = state["last_run"]
            state["status"] = "paused" if state["paused"] else "stopped"
            store.audit("analysis_completed", {"count":len(results)})
            return {"signals":results}
        except HTTPException:
            state["status"] = "paused" if state["paused"] else "stopped"
            raise
        except (ValueError, BrokerError) as exc:
            state["status"] = "error"; state["last_error"] = str(exc)
            store.audit("analysis_error", {"message":str(exc)})
            raise HTTPException(503, str(exc)) from None


async def scheduled_analysis():
    store.audit("scheduler_started", {})
    try:
        result = await run_analysis(RunRequest())
        store.audit("scheduler_completed", {"count": len(result["signals"])})
        state["scheduler_error"] = None
    except HTTPException as exc:
        state["scheduler_error"] = exc.detail
        store.audit("scheduler_error", {"message":exc.detail})
    except Exception as exc:
        message = f"Scheduled run failed ({type(exc).__name__})"
        state["scheduler_error"] = message
        store.audit("scheduler_error", {"message":message})
    state["next_scheduled_run"] = next_run().isoformat()

    if not isinstance(broker, DemoBroker):
        await refresh_daily_report()


report_lock = asyncio.Lock()


@app.post("/api/daily-report")
async def refresh_daily_report():
    if isinstance(broker, DemoBroker):
        raise HTTPException(409, "Connect a paper account to generate the daily report")
    async with report_lock:
        return await asyncio.to_thread(collect, store, broker, reconcile_paper_state)


@app.get("/api/daily-report/{day}")
def saved_daily_report(day: str):
    result = store.daily_report(day)
    if result is None:
        raise HTTPException(404, "No paper report saved for this date")
    return result


@app.post("/api/pause")
async def pause():
    state["paused"] = not state["paused"]
    state["status"] = "paused" if state["paused"] else "stopped"
    store.audit("pause_changed", {"paused":state["paused"]})
    return state


@app.post("/api/emergency-stop")
async def emergency_stop():
    state["emergency_stop"] = True; state["status"] = "stopped"
    store.audit("emergency_stop", {"active":True})
    return state


class ClearStopRequest(ControlRequest):
    confirmed: bool = False


@app.post("/api/emergency-stop/clear")
async def clear_stop(request: ClearStopRequest):
    if not request.confirmed:
        raise HTTPException(400, "Confirm before clearing the emergency stop")
    if run_lock.locked():
        raise HTTPException(409, "Wait for the active run to finish before clearing the stop")
    if state["emergency_stop"]:
        store.audit("emergency_stop_cleared", {})
        state["emergency_stop"] = False
        state["status"] = "paused" if state["paused"] else "stopped"
    return state
