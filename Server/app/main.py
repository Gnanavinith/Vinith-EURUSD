"""
Main FastAPI application for EUR/USD Forex Signal-Only Engine (Phase 1).
- Uses Twelve Data read-only EUR/USD candles (15min, 1h, 4h, 1day) at candle close.
- Never executes orders (EXECUTION_ENABLED=false hard-enforced; zero order functions).
- Persists to separate MongoDB collections (eurusd_candles, eurusd_signals, eurusd_stats, eurusd_state).
"""
from __future__ import annotations

import os
import sys

_server_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _server_dir not in sys.path:
    sys.path.insert(0, _server_dir)

import asyncio
from datetime import datetime, timezone
import logging
import time
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse

from app.backtest import EurUsdBacktester
from app.config import config
from app.db import (
    close_mongo,
    connect_mongo,
    get_candles_from_db,
    get_daily_stats_from_db,
    get_signals_from_db,
    get_state_from_db,
    get_telegram_subscribers,
    remove_telegram_subscriber,
    save_candles_to_db,
    save_daily_stat_to_db,
    save_signal_to_db,
    save_state_to_db,
    upsert_telegram_subscriber,
)
from app.indicators import adx, ema, rsi
from app.regime import detect_regime
from app.signal_engine import EurUsdSignalEngine
from app.telegram import telegram_notifier
from app.twelvedata_client import TwelveDataClient, canonical_interval, is_forex_market_open

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("main")

td_client = TwelveDataClient(config.twelvedata, symbol=config.instrument.symbol)
signal_engine = EurUsdSignalEngine(cfg=config, client=td_client, notifier=telegram_notifier)

log.info(
    "Phase 1 Signal-Only Mode active | symbol=%s execution_enabled=%s paper_mode=%s telegram_configured=%s",
    config.instrument.symbol,
    config.execution_enabled,
    config.paper_mode,
    telegram_notifier.is_configured(),
)

_ws_clients: list[WebSocket] = []
engine_task: asyncio.Task | None = None
_started_at: float = time.time()
_last_cycle_at: float | None = None
_last_heartbeat_at: float | None = None


async def _persist_cycle_outputs(cycle_result: dict) -> None:
    sig = cycle_result.get("signal")
    if sig and cycle_result.get("action") in (
        "new_signal",
        "signal_tp1_hit",
        "signal_tp2_hit",
        "signal_sl_hit",
        "signal_invalidated",
        "signal_expired",
        "monitoring_active",
    ):
        await save_signal_to_db(sig)

    await save_state_to_db("engine_state", signal_engine.export_state())
    await save_state_to_db("credit_budget", td_client.budget.snapshot())


async def _sync_cached_candles_to_db() -> None:
    for iv in config.twelvedata.intervals:
        df = td_client.load_cached_candles(iv)
        if not df.empty:
            await save_candles_to_db(
                config.instrument.symbol,
                canonical_interval(iv),
                df.tail(50).to_dict(orient="records"),
            )


async def signal_loop():
    """
    Credit-budget-safe background scheduler:
    - Wakes every 30s to check UTC clock without making API calls.
    - Skips weekend/holiday forex market closure cleanly.
    - Fetches candle series ONLY at closed bar boundaries (15m/1h/4h/1day).
    - Polls /price at most every 2 minutes ONLY while an active/pending signal exists.
    - Dispatches daily summary at 21:00 UTC.
    """
    log.info("Starting EurUsdSignalEngine smart scheduler loop...")
    signal_engine.initialize()
    await asyncio.sleep(1)

    while True:
        try:
            global _last_cycle_at, _last_heartbeat_at
            _last_heartbeat_at = time.time()
            now_dt = datetime.now(timezone.utc)
            market_open, market_reason = is_forex_market_open(now_dt, config.twelvedata)
            active_sig = signal_engine.signal_logger.get_active_signal()

            should_run = False
            if market_open:
                if td_client.is_interval_due("15min"):
                    should_run = True
                elif active_sig is not None and td_client.budget.can_poll_price(config.twelvedata.active_price_poll_sec):
                    should_run = True

            if not market_open:
                _last_cycle_at = time.time()
                signal_engine.last_diagnostic = {
                    "timestamp": int(_last_cycle_at),
                    "price": signal_engine.last_price,
                    "market_status": market_reason,
                    "reason": f"Forex market closed ({market_reason})",
                }
            elif should_run:
                cycle_result = await asyncio.to_thread(signal_engine.run_cycle)
                _last_cycle_at = time.time()
                log.info(
                    "Signal cycle: action=%s reason=%s",
                    cycle_result.get("action"),
                    cycle_result.get("reason", ""),
                )
                await _persist_cycle_outputs(cycle_result)
                await _sync_cached_candles_to_db()
                await _broadcast({"type": "signal_update", "result": cycle_result})
            elif _last_cycle_at is None:
                # Initial warm hydration from cache on boot (0 API credits if cached)
                df_cached = td_client.load_cached_candles("15min")
                if not df_cached.empty:
                    signal_engine.last_price = round(float(df_cached["close"].iloc[-1]), 5)
                _last_cycle_at = time.time()

            # Check 21:00 UTC daily summary
            summary = await asyncio.to_thread(signal_engine.maybe_send_daily_summary)
            if summary is not None:
                await save_daily_stat_to_db(summary)

        except asyncio.CancelledError:
            log.info("Signal loop cancelled; shutting down gracefully.")
            raise
        except Exception as e:
            log.error("Error in signal loop: %s", e)

        await asyncio.sleep(30)


async def _broadcast(payload: dict):
    dead = []
    for ws in _ws_clients:
        try:
            await ws.send_json(payload)
        except Exception:
            dead.append(ws)
    for ws in dead:
        if ws in _ws_clients:
            _ws_clients.remove(ws)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await connect_mongo()

    # 1. Hydrate signals from MongoDB
    try:
        db_sigs = await get_signals_from_db(200)
        existing_ids = {s.get("id") for s in signal_engine.signal_logger.list_signals(500)}
        for s in reversed(db_sigs):
            if s.get("id") and s.get("id") not in existing_ids:
                signal_engine.signal_logger.upsert_signal(s)
    except Exception as e:
        log.warning("Could not hydrate signals from MongoDB: %s", e)

    # 2. Hydrate cached candles from MongoDB so restart does not refetch history
    try:
        for iv in config.twelvedata.intervals:
            canon = canonical_interval(iv)
            local_df = td_client.load_cached_candles(canon)
            if local_df.empty:
                db_rows = await get_candles_from_db(config.instrument.symbol, canon, limit=300)
                if db_rows:
                    import pandas as pd
                    td_client.save_cached_candles(canon, pd.DataFrame(db_rows))
                    log.info("Hydrated %d %s candles from MongoDB.", len(db_rows), canon)
    except Exception as e:
        log.warning("Could not hydrate candles from MongoDB: %s", e)

    # 3. Hydrate engine & credit state from MongoDB
    try:
        eng_state = await get_state_from_db("engine_state")
        if eng_state:
            signal_engine.hydrate_state(eng_state)
    except Exception as e:
        log.warning("Could not hydrate engine state from MongoDB: %s", e)

    # 4. Hydrate Telegram subscribers
    try:
        db_subs = await get_telegram_subscribers()
        telegram_notifier.merge_subscribers([s.get("chat_id") for s in db_subs if s.get("chat_id")])
        for seed_id in telegram_notifier._parse_env_chat_ids():
            await upsert_telegram_subscriber(seed_id, {"chat_type": "seed", "subscribed_ts": int(time.time())})
    except Exception as e:
        log.warning("Could not hydrate Telegram subscribers from MongoDB: %s", e)

    global engine_task
    engine_task = asyncio.create_task(signal_loop())
    try:
        yield
    finally:
        if engine_task:
            engine_task.cancel()
            try:
                await engine_task
            except asyncio.CancelledError:
                pass
        await close_mongo()


_cors_origins = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:5174",
    "http://127.0.0.1:5174",
    "http://localhost:3000",
    "https://complete-trade-auto-eurusd-backend.onrender.com",
]
_extra_origin = os.getenv("CLIENT_ORIGIN", "").strip()
if _extra_origin:
    _cors_origins.extend([o.strip() for o in _extra_origin.split(",") if o.strip()])

app = FastAPI(title="EUR/USD Signal-Only Forex Engine (Phase 1)", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_origin_regex=r"https://.*\.netlify\.app|https://.*\.onrender\.com",
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/privacy", response_class=HTMLResponse)
def privacy_policy():
    return """
    <!DOCTYPE html>
    <html lang="en">
    <head>
        <meta charset="UTF-8">
        <meta name="viewport" content="width=device-width, initial-scale=1.0">
        <title>Privacy Policy - EUR/USD Forex Signal Engine</title>
        <style>
            body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; line-height: 1.6; color: #333; max-width: 800px; margin: 40px auto; padding: 0 20px; background: #f9fafb; }
            .container { background: #fff; padding: 40px; border: 1px solid #e5e7eb; border-radius: 8px; }
        </style>
    </head>
    <body>
        <div class="container">
            <h1>Privacy Policy</h1>
            <p>In Phase 1 (Signal-Only Mode), this service analyzes read-only EUR/USD market data from Twelve Data and delivers educational trade signals via Telegram and the web dashboard without executing any orders.</p>
        </div>
    </body>
    </html>
    """


@app.api_route("/", methods=["GET", "HEAD"])
@app.api_route("/health", methods=["GET", "HEAD"])
async def health():
    now = time.time()
    loop_stopped = engine_task is not None and engine_task.done()
    hb = _last_heartbeat_at or _last_cycle_at
    stale_loop = (
        (hb is not None and (now - hb) > 300)
        or (engine_task is not None and hb is None and (now - _started_at) > 300)
    )
    if loop_stopped or stale_loop:
        return JSONResponse(
            status_code=503,
            content={
                "status": "stalled",
                "mode": "SIGNAL_ONLY",
                "execution_enabled": False,
                "loop_stopped": loop_stopped,
                "seconds_since_heartbeat": round(now - (hb or _started_at), 1),
            },
        )
    return {
        "status": "ok",
        "mode": "SIGNAL_ONLY",
        "execution_enabled": False,
        "symbol": config.instrument.symbol,
        "telegram_configured": telegram_notifier.is_configured(),
        "seconds_since_last_cycle": round(now - _last_cycle_at, 1) if _last_cycle_at else None,
        "seconds_since_heartbeat": round(now - _last_heartbeat_at, 1) if _last_heartbeat_at else None,
    }


@app.api_route("/status", methods=["GET", "HEAD"])
def get_status():
    active_signal = signal_engine.signal_logger.get_active_signal()
    latest_signal = signal_engine.signal_logger.get_latest_signal()
    stats = signal_engine.signal_logger.compute_stats()
    budget = td_client.budget.snapshot()
    market_open, market_reason = is_forex_market_open(datetime.now(timezone.utc), config.twelvedata)

    target_sig = active_signal or latest_signal
    bucket_estimate = None
    if target_sig and signal_engine.bucket_stats is not None:
        try:
            bucket_estimate = signal_engine.bucket_stats.lookup_signal_bucket(target_sig)
        except Exception:
            bucket_estimate = None

    return {
        "mode": "SIGNAL_ONLY",
        "execution_enabled": False,
        "paper_mode": config.paper_mode,
        "symbol": config.instrument.symbol,
        "display_symbol": config.instrument.display_symbol,
        "price": signal_engine.last_price,
        "market_open": market_open,
        "market_status": market_reason,
        "last_cycle_at": _last_cycle_at,
        "last_cycle_iso": datetime.fromtimestamp(_last_cycle_at, tz=timezone.utc).isoformat() if _last_cycle_at else None,
        "seconds_since_last_cycle": round(time.time() - _last_cycle_at, 1) if _last_cycle_at else None,
        "credits_used_today": budget["credits_today"],
        "credits_daily_limit": budget["daily_limit"],
        "credits_safe_cap": budget["daily_soft_cap"],
        "credit_budget": budget,
        "active_signal": active_signal,
        "latest_signal": latest_signal,
        "bucket_estimate": bucket_estimate,
        "stats": stats,
        "diagnostic": signal_engine.last_diagnostic,
        "telegram_configured": telegram_notifier.is_configured(),
        "cooldown_until_ts": signal_engine.last_cooldown_until_ts,
        "engine_state": signal_engine.export_state(),
    }


@app.get("/config")
def get_config():
    """Return active Phase 1 EUR/USD Signal-Only configuration."""
    return {
        "mode": "SIGNAL_ONLY",
        "execution_enabled": False,
        "paper_mode": config.paper_mode,
        "instrument": {
            "symbol": config.instrument.symbol,
            "display_symbol": config.instrument.display_symbol,
            "pip_size": config.instrument.pip_size,
            "price_decimals": config.instrument.price_decimals,
            "spread_pips": config.instrument.spread_pips,
            "slippage_pips": config.instrument.slippage_pips,
        },
        "risk": {
            "account_balance_usd": config.risk.account_balance_usd,
            "default_risk_pct": config.risk.default_risk_pct,
            "reduced_risk_pct": config.risk.reduced_risk_pct,
            "min_rr_ratio": config.risk.min_rr_ratio,
            "preferred_rr_ratio": config.risk.preferred_rr_ratio,
            "tp1_fraction": config.risk.tp1_fraction,
        },
        "global_rules": {
            "primary_timeframe": config.strategy.timeframe,
            "sessions_utc": [
                f"{config.strategy.london_start_utc}-{config.strategy.london_end_utc} (London)",
                f"{config.strategy.ny_start_utc}-{config.strategy.ny_end_utc} (New York)",
                f"{config.strategy.overlap_start_utc}-{config.strategy.overlap_end_utc} (Overlap)",
            ],
            "min_confluence_score": config.strategy.min_confluence_score,
            "high_conviction_score": config.strategy.high_conviction_score,
            "max_signals_per_day": config.strategy.max_signals_per_day,
            "max_active_signals": config.strategy.max_active_signals,
            "stop_after_consecutive_sl": config.strategy.stop_after_consecutive_sl,
            "signal_expiry_candles": config.strategy.signal_expiry_candles,
            "news_blackout_minutes": config.strategy.news_blackout_minutes,
        },
        "strategies": {
            "london_breakout": config.strategy.london_breakout.enabled,
            "ema_pullback": config.strategy.ema_pullback.enabled,
            "rsi_bb_reversion": config.strategy.rsi_bb_reversion.enabled,
            "pivot_round": config.strategy.pivot_round.enabled,
            "macd_ema": config.strategy.macd_ema.enabled,
            "smc": config.strategy.smc.enabled,
            "harmonics": config.strategy.harmonics.enabled,
        },
        "twelvedata": {
            "configured": bool(config.twelvedata.api_key),
            "daily_limit": config.twelvedata.daily_credit_limit,
            "daily_safe_cap": int(config.twelvedata.daily_credit_limit * config.twelvedata.daily_budget_pct),
            "minute_limit": config.twelvedata.minute_credit_limit,
            "intervals": config.twelvedata.intervals,
        },
        "telegram": {
            "configured": telegram_notifier.is_configured(),
            "has_token": bool(telegram_notifier.bot_token),
            "has_chat_id": bool(telegram_notifier.chat_id),
            "subscriber_count": len(telegram_notifier.get_target_chat_ids()),
        },
    }


@app.get("/api/eurusd/signals")
async def api_eurusd_signals(
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=50, ge=1, le=200),
    status: Optional[str] = Query(default=None),
    strategy: Optional[str] = Query(default=None),
):
    """Paged EUR/USD signals endpoint."""
    offset = (page - 1) * limit
    items = signal_engine.signal_logger.list_signals(limit=limit, offset=offset, status=status, strategy=strategy)
    total = signal_engine.signal_logger.count_signals(status=status, strategy=strategy)
    total_pages = max(1, (total + limit - 1) // limit)
    return {
        "symbol": config.instrument.symbol,
        "page": page,
        "limit": limit,
        "total": total,
        "total_pages": total_pages,
        "items": items,
    }


@app.get("/api/eurusd/stats")
async def api_eurusd_stats():
    """EUR/USD aggregate and daily stats plus credit budget usage."""
    daily = await get_daily_stats_from_db(limit=30)
    return {
        "symbol": config.instrument.symbol,
        "stats": signal_engine.signal_logger.compute_stats(),
        "daily_stats": daily,
        "credit_budget": td_client.budget.snapshot(),
    }


@app.get("/api/eurusd/candles")
async def api_eurusd_candles(
    interval: str = Query(default="15min", pattern="^(5min|15min|1h|4h|1day|5m|15m|1d)$"),
    limit: int = Query(default=300, ge=10, le=1000),
):
    """Return cached closed EUR/USD OHLC candles (falls back to DB cache, then Twelve Data if needed)."""
    canon = canonical_interval(interval)
    df = td_client.load_cached_candles(canon)
    if df.empty:
        db_rows = await get_candles_from_db(config.instrument.symbol, canon, limit=limit)
        if db_rows:
            return {"symbol": config.instrument.symbol, "interval": canon, "count": len(db_rows), "candles": db_rows[-limit:]}
        df = await asyncio.to_thread(td_client.get_candles, canon)
        if not df.empty:
            await save_candles_to_db(config.instrument.symbol, canon, df.tail(limit).to_dict(orient="records"))

    records = df.tail(limit).to_dict(orient="records") if not df.empty else []
    return {
        "symbol": config.instrument.symbol,
        "interval": canon,
        "count": len(records),
        "candles": records,
    }


@app.get("/signals")
def list_signals(limit: int = 100):
    """Compatibility list endpoint returning EUR/USD signal records."""
    return signal_engine.signal_logger.list_signals(limit=limit)


@app.get("/signals/stats")
def signal_stats():
    """Compatibility stats endpoint."""
    return signal_engine.signal_logger.compute_stats()


@app.post("/signals/scan")
async def scan_signals_now():
    """Trigger an immediate read-only EUR/USD analysis cycle (never executes orders)."""
    cycle_result = await asyncio.to_thread(signal_engine.run_cycle, False)
    global _last_cycle_at
    _last_cycle_at = time.time()
    await _persist_cycle_outputs(cycle_result)
    await _sync_cached_candles_to_db()
    await _broadcast({"type": "signal_update", "result": cycle_result})
    return cycle_result


@app.post("/test-telegram")
def test_telegram(message: str = "EUR/USD Signal Engine (Phase 1): Telegram bot connected!"):
    success, detail = telegram_notifier.send_message(message)
    return {
        "success": success,
        "detail": detail,
        "configured": telegram_notifier.is_configured(),
        "has_token": bool(telegram_notifier.bot_token),
        "has_chat_id": bool(telegram_notifier.chat_id),
        "chat_id": telegram_notifier.chat_id,
        "subscriber_count": len(telegram_notifier.get_target_chat_ids()),
    }


@app.get("/telegram/subscribers")
async def list_telegram_subscribers():
    db_subs = await get_telegram_subscribers()
    return {
        "target_chat_ids": telegram_notifier.get_target_chat_ids(),
        "count": len(telegram_notifier.get_target_chat_ids()),
        "db_subscribers": db_subs,
    }


@app.post("/telegram/webhook")
async def telegram_webhook(update: dict):
    now_ts = int(time.time())
    msg = update.get("message") or update.get("edited_message") or update.get("channel_post") or {}
    chat = msg.get("chat") or {}
    chat_id = chat.get("id")

    if chat_id is not None:
        text = str(msg.get("text") or "").strip()
        cmd = text.split()[0].split("@")[0].lower() if text.startswith("/") else ""
        sender = msg.get("from") or {}
        meta = {
            "chat_type": chat.get("type"),
            "username": sender.get("username") or chat.get("username"),
            "first_name": sender.get("first_name") or chat.get("first_name"),
            "last_name": sender.get("last_name") or chat.get("last_name"),
            "title": chat.get("title"),
            "subscribed_ts": now_ts,
        }
        if cmd == "/start":
            telegram_notifier.add_subscriber(chat_id)
            await upsert_telegram_subscriber(str(chat_id), meta)
            telegram_notifier.send_to_chat(
                chat_id,
                "✅ Subscribed to EUR/USD Forex Signals (Phase 1).\n"
                "Send /stop anytime to unsubscribe.\n\n"
                "Educational signals. Not investment advice. Past performance does not guarantee future results.",
            )
            return {"ok": True, "action": "subscribed", "chat_id": str(chat_id)}

        if cmd == "/stop":
            telegram_notifier.remove_subscriber(chat_id)
            await remove_telegram_subscriber(str(chat_id))
            telegram_notifier.send_to_chat(chat_id, "🛑 Unsubscribed from EUR/USD signals. Send /start anytime to resubscribe.")
            return {"ok": True, "action": "unsubscribed", "chat_id": str(chat_id)}

    return {"ok": True, "action": "ignored"}


@app.get("/symbols")
def symbols():
    df_15m = td_client.load_cached_candles("15min")
    price = signal_engine.last_price
    if not df_15m.empty and price <= 0:
        price = round(float(df_15m["close"].iloc[-1]), 5)
        signal_engine.last_price = price
    active = signal_engine.signal_logger.get_active_signal()
    return [
        {
            "symbol": config.instrument.symbol,
            "display_symbol": config.instrument.display_symbol,
            "price": price,
            "active_signal": 1 if active else 0,
        }
    ]


@app.get("/stats/buckets")
def stats_buckets():
    if signal_engine.bucket_stats is None:
        return {"meta": {}, "buckets": {}}
    data = signal_engine.bucket_stats.to_dict()
    return {"meta": data.get("meta", {}), "buckets": data.get("buckets", {})}


@app.get("/backtest")
def run_backtest(
    strategy: Optional[str] = Query(default=None),
    spread_pips: Optional[float] = Query(default=None, ge=0.0, le=10.0),
    slippage_pips: Optional[float] = Query(default=None, ge=0.0, le=10.0),
    limit: int = Query(default=300, ge=80, le=1500),
):
    """Run zero-lookahead EUR/USD backtest on cached/downloaded Twelve Data candles."""
    try:
        df_15m = td_client.load_cached_candles("15min")
        if df_15m.empty:
            df_15m = td_client.get_candles("15min")
        if df_15m.empty:
            return {"error": "No cached or fetched EUR/USD 15min candles available for backtesting."}

        df_1h = td_client.load_cached_candles("1h")
        df_4h = td_client.load_cached_candles("4h")
        df_1d = td_client.load_cached_candles("1day")

        bt = EurUsdBacktester(
            df_15m=df_15m.tail(limit),
            df_1h=df_1h if not df_1h.empty else None,
            df_4h=df_4h if not df_4h.empty else None,
            df_1d=df_1d if not df_1d.empty else None,
            initial_equity=config.risk.account_balance_usd,
            spread_pips=spread_pips,
            slippage_pips=slippage_pips,
            cfg=config,
            only_strategy=strategy,
        )
        return bt.run()
    except Exception as e:
        log.error("Backtest error: %s", e)
        return {"error": str(e)}


@app.get("/debug/last-decision")
def get_last_decision():
    return signal_engine.last_diagnostic if signal_engine.last_diagnostic else {"status": "no_cycle_run_yet"}


@app.get("/ai-analysis")
def get_ai_analysis():
    from app.ai_analyst import ai_analyst
    if ai_analyst.latest_analysis:
        return {"success": True, "analysis": ai_analyst.latest_analysis}

    try:
        df_15m = td_client.load_cached_candles("15min")
        price = float(df_15m["close"].iloc[-1]) if not df_15m.empty else (signal_engine.last_price or 1.08500)
        rsi_val = float(rsi(df_15m["close"], 14).iloc[-1]) if len(df_15m) >= 15 else 50.0
        adx_val = float(adx(df_15m, 14).iloc[-1]) if len(df_15m) >= 15 else 25.0
        ema9 = float(ema(df_15m["close"], 9).iloc[-1]) if len(df_15m) >= 10 else price
        ema21 = float(ema(df_15m["close"], 21).iloc[-1]) if len(df_15m) >= 22 else price
        regime = detect_regime(df_15m).value if len(df_15m) >= 30 else "TREND"

        analysis = ai_analyst.analyze_market(
            symbol=config.instrument.symbol,
            price=price,
            regime=regime,
            rsi=rsi_val,
            adx=adx_val,
            ema_fast=ema9,
            ema_slow=ema21,
            trend_1h="BULLISH" if ema9 > ema21 else "BEARISH",
        )
        return {"success": True, "analysis": analysis}
    except Exception as e:
        return {"success": False, "error": str(e)}


@app.post("/ai-analysis/generate")
def generate_ai_analysis(send_notifications: bool = False):
    from app.ai_analyst import ai_analyst
    try:
        df_15m = td_client.load_cached_candles("15min")
        price = float(df_15m["close"].iloc[-1]) if not df_15m.empty else (signal_engine.last_price or 1.08500)
        rsi_val = float(rsi(df_15m["close"], 14).iloc[-1]) if len(df_15m) >= 15 else 50.0
        adx_val = float(adx(df_15m, 14).iloc[-1]) if len(df_15m) >= 15 else 25.0
        ema9 = float(ema(df_15m["close"], 9).iloc[-1]) if len(df_15m) >= 10 else price
        ema21 = float(ema(df_15m["close"], 21).iloc[-1]) if len(df_15m) >= 22 else price
        regime = detect_regime(df_15m).value if len(df_15m) >= 30 else "TREND"

        analysis = ai_analyst.analyze_market(
            symbol=config.instrument.symbol,
            price=price,
            regime=regime,
            rsi=rsi_val,
            adx=adx_val,
            ema_fast=ema9,
            ema_slow=ema21,
            trend_1h="BULLISH" if ema9 > ema21 else "BEARISH",
        )
        dispatch_result = ai_analyst.dispatch_notifications(analysis) if send_notifications else None
        return {"success": True, "analysis": analysis, "dispatch": dispatch_result}
    except Exception as e:
        return {"success": False, "error": str(e)}


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await websocket.accept()
    _ws_clients.append(websocket)
    try:
        await websocket.send_json({"type": "init", "status": get_status()})
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        if websocket in _ws_clients:
            _ws_clients.remove(websocket)
    except Exception:
        if websocket in _ws_clients:
            _ws_clients.remove(websocket)
