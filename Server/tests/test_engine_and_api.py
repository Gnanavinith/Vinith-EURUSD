from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
import numpy as np
import pandas as pd

from app.backtest import EurUsdBacktester
from app.config import AppConfig, InstrumentConfig, RiskConfig, StrategyConfig
from app.main import app
from app.signal_engine import EurUsdSignalEngine, advance_signal_lifecycle, compute_confluence_score
from app.signal_logger import SignalLogger
from app.stats.bucket_stats import BucketStatsTracker
from app.strategies.base import StrategyCandidate, get_trading_session, is_news_blackout
from app.telegram import DISCLAIMER_TEXT, TelegramNotifier
from app.twelvedata_client import CreditBudgetTracker, TwelveDataClient


def test_global_sessions_and_news_blackout():
    # 08:00 UTC -> London
    ok_ldn, sess_ldn, w_ldn = get_trading_session(int(datetime(2026, 12, 9, 8, 0, tzinfo=timezone.utc).timestamp()))
    assert ok_ldn is True and sess_ldn == "LONDON" and w_ldn == 1

    # 13:00 UTC -> London-NY Overlap (strongest weight)
    ok_ov, sess_ov, w_ov = get_trading_session(int(datetime(2026, 12, 9, 13, 0, tzinfo=timezone.utc).timestamp()))
    assert ok_ov is True and sess_ov == "LONDON_NY_OVERLAP" and w_ov == 2

    # 22:30 UTC -> Off session
    ok_off, _, w_off = get_trading_session(int(datetime(2026, 12, 9, 22, 30, tzinfo=timezone.utc).timestamp()))
    assert ok_off is False and w_off == 0

    events = [{"date": "2026-12-16", "time": "13:30", "label": "US CPI"}]
    ts_inside = int(datetime(2026, 12, 16, 13, 15, tzinfo=timezone.utc).timestamp())
    ts_outside = int(datetime(2026, 12, 16, 14, 15, tzinfo=timezone.utc).timestamp())
    assert is_news_blackout(ts_inside, events=events, blackout_minutes=30)[0] is True
    assert is_news_blackout(ts_outside, events=events, blackout_minutes=30)[0] is False


def test_confluence_scoring_and_lifecycle_expiry_invalidation(tmp_path: Path):
    start = datetime(2026, 12, 9, 0, 0, tzinfo=timezone.utc)
    df_15m = pd.DataFrame(
        [
            {
                "time": int((start + timedelta(minutes=15 * i)).timestamp()),
                "open": 1.08480,
                "high": 1.08540,
                "low": 1.08460,
                "close": 1.08500,
            }
            for i in range(40)
        ]
    )
    cand = StrategyCandidate(
        strategy="London Breakout",
        direction="BUY",
        entry=1.08500,  # exact 50-pip round number -> +20 key level
        sl=1.08350,
        tp1=1.08650,
        tp2=1.08800,
        sl_pips=15.0,
        tp1_pips=15.0,
        tp2_pips=30.0,
        rr=2.0,
        timeframe="15min",
        setup_bar_ts=int(df_15m["time"].iloc[-1]),
        setup_swing_price=1.08350,
        reason="closed above Asian range high 1.08480",
    )
    recent = [{"strategy": "EMA Trend Pullback", "direction": "BUY", "ts": cand.setup_bar_ts - 1800}]
    score, bd = compute_confluence_score(cand, "BULLISH", df_15m, None, recent)
    assert score == 100
    assert bd["valid_setup"] == 40
    assert bd["trend_agreement"] == 20
    assert bd["key_level"] == 20
    assert bd["second_strategy"] == 20

    # Pending signal expires after 8 candles (8 * 900s = 7200s)
    sig = {
        "id": "s1",
        "direction": "BUY",
        "status": "pending",
        "entry": 1.08400,
        "sl": 1.08250,
        "tp1": 1.08700,
        "tp2": 1.08850,
        "setup_swing_price": 1.08250,
        "created_ts": 1000000,
    }
    upd, notif = advance_signal_lifecycle(sig, bar_high=1.08500, bar_low=1.08450, bar_close=1.08480, now_ts=1000000 + 8 * 900, expiry_candles=8)
    assert sig["status"] == "expired"
    assert notif["event"] == "EXPIRED"

    # Pending signal invalidates if candle closes beyond setup swing
    sig2 = dict(sig, status="pending", created_ts=1000000)
    upd2, notif2 = advance_signal_lifecycle(sig2, bar_high=1.08300, bar_low=1.08260, bar_close=1.08240, now_ts=1000900, expiry_candles=8)
    assert sig2["status"] == "invalidated"
    assert notif2["event"] == "INVALIDATED"


def test_telegram_format_and_first_message_disclaimer(tmp_path: Path):
    notif = TelegramNotifier(
        min_interval_seconds=0.0,
        subscribers_file=str(tmp_path / "subs.json"),
        state_file=str(tmp_path / "state.json"),
    )
    sig = {
        "strategy": "London Breakout",
        "direction": "BUY",
        "entry": 1.08500,
        "sl": 1.08350,
        "tp1": 1.08650,
        "tp2": 1.08800,
        "sl_pips": 15.0,
        "tp1_pips": 15.0,
        "tp2_pips": 30.0,
        "rr": 2.0,
        "score": 80,
        "lots": 0.40,
        "risk_pct": 1.0,
        "reason": "closed above Asian range high 1.08480",
    }
    msg = notif.format_new_signal(sig)
    assert "EURUSD BUY | London Breakout" in msg
    assert "Entry: 1.08500" in msg
    assert "SL: 1.08350 (15.0 pips)" in msg
    assert "TP1: 1.08650 (15.0 pips) | TP2: 1.08800 (30.0 pips)" in msg
    assert "R:R 1:2.0 | Score 80" in msg
    assert "Lots (1% risk): 0.40" in msg

    sent_payloads = []
    with patch.object(notif, "get_target_chat_ids", return_value=["12345"]), patch.object(
        notif, "send_to_chat", side_effect=lambda cid, txt, timeout=10.0: (sent_payloads.append(txt) or (True, "ok"))
    ), patch("app.telegram.os.getenv", return_value="fake_token"):
        notif.send_message(msg)
        notif.send_message("Second message")

    assert DISCLAIMER_TEXT in sent_payloads[0]
    assert DISCLAIMER_TEXT not in sent_payloads[1]


def test_fastapi_endpoints_and_phase1_safety():
    cfg = AppConfig()
    assert cfg.execution_enabled is False

    # Ensure zero order execution modules/endpoints exist
    route_paths = {r.path for r in app.routes}
    for forbidden in ("/start", "/stop", "/stop-all", "/test-entry", "/place-order"):
        assert forbidden not in route_paths

    client = TestClient(app)
    r_health = client.get("/health")
    assert r_health.status_code == 200
    assert r_health.json()["execution_enabled"] is False
    assert client.head("/health").status_code == 200
    assert client.get("/").status_code == 200
    assert client.head("/").status_code == 200

    r_status = client.get("/status")
    assert r_status.status_code == 200
    assert client.head("/status").status_code == 200
    st = r_status.json()
    assert "credits_used_today" in st
    assert "active_signal" in st
    assert "telegram_configured" in st

    r_sigs = client.get("/api/eurusd/signals?page=1&limit=10")
    assert r_sigs.status_code == 200
    assert "items" in r_sigs.json() and "total" in r_sigs.json()

    r_stats = client.get("/api/eurusd/stats")
    assert r_stats.status_code == 200
    assert "stats" in r_stats.json() and "credit_budget" in r_stats.json()

    r_candles = client.get("/api/eurusd/candles?interval=15min")
    assert r_candles.status_code == 200
    assert r_candles.json()["interval"] == "15min"


def test_backtester_replay_produces_metrics():
    start = datetime(2026, 12, 7, 0, 0, tzinfo=timezone.utc)
    n = 320
    t_arr = [int((start + timedelta(minutes=15 * i)).timestamp()) for i in range(n)]
    prices = 1.08000 + np.linspace(0.0, 0.0080, n) + np.sin(np.arange(n) * 0.25) * 0.0012
    df_15m = pd.DataFrame(
        {
            "time": t_arr,
            "open": prices - 0.0002,
            "high": prices + 0.0005,
            "low": prices - 0.0005,
            "close": prices,
            "volume": np.full(n, 100.0),
        }
    )
    bt = EurUsdBacktester(df_15m=df_15m, initial_equity=6000.0, spread_pips=1.0, slippage_pips=0.2)
    res = bt.run()
    assert res["symbol"] == "EUR/USD"
    assert res["cycles_evaluated"] > 0
    assert "by_strategy" in res
    assert "total_pips" in res
    assert "profit_factor" in res
    assert "max_drawdown_r" in res
