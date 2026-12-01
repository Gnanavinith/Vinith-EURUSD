"""
Unit tests for Phase 1 Signal-Only SMC Engine, Execution Hard-Blocks,
Telegram Formatting, Signal Lifecycle (Entry/TP1/TP2/SL/Expiry/Cooldown),
and Performance Stats (Win Rate, Avg RR, Max Drawdown).
Run: py Server/test_smc_strategy.py
"""
import os
import sys
import tempfile
from datetime import datetime, timezone

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app.config import AppConfig, DeltaConfig, RiskConfig, StrategyConfig, config
from app.delta_client import DeltaAPIError, DeltaClient
from app.execution import ExecutionEngine
from app.risk import RiskManager
from app.signal_engine import SignalOnlyEngine
from app.signal_logger import SignalLogger
from app.strategies.smc import (
    SmcStrategy,
    detect_swings,
    find_liquidity_pools,
    is_high_impact_news_window,
    is_in_trading_session,
)
from app.telegram import TelegramNotifier


def _make_bullish_htf_df() -> pd.DataFrame:
    rows = []
    t0 = int(datetime(2026, 11, 10, 0, 0, tzinfo=timezone.utc).timestamp())
    closes = [
        60000, 60200, 60500, 60900, 61200, 60800, 60400, 60600,
        61000, 61500, 62000, 62400, 61900, 61500, 61300, 61700,
        62200, 62800, 63300, 63800, 63400, 62900, 62700, 63100,
        63600, 64100, 64500, 64800, 64400, 64100, 64500, 65000,
    ]
    for i, c in enumerate(closes):
        o = closes[i - 1] if i > 0 else c - 100
        h = max(o, c) + 120
        l = min(o, c) - 120
        rows.append({"time": t0 + i * 3600, "open": float(o), "high": float(h), "low": float(l), "close": float(c), "volume": 1000.0})
    return pd.DataFrame(rows)


def _make_bullish_15m_smc_df(retrace_touched: bool = True) -> pd.DataFrame:
    candles = []
    base_pattern = [
        (63300, 63500, 63200, 63400),
        (63400, 63600, 63250, 63300),
        (63300, 63450, 63050, 63150),
        (63150, 63250, 63000, 63100),
        (63100, 63400, 63080, 63350),
        (63350, 64200, 63300, 64100),
        (64100, 64150, 63700, 63800),
        (63800, 63900, 63400, 63500),
        (63500, 63600, 63010, 63120),
        (63120, 63420, 63100, 63360),
    ]
    for i in range(36):
        candles.append(base_pattern[i % len(base_pattern)])

    candles.extend([
        (63350, 63380, 63100, 63150),
        (63150, 63220, 63080, 63180),
        (63180, 63280, 63120, 63220),
        (63220, 63400, 63200, 63320),  # swing high = 63400
        (63320, 63350, 63150, 63180),
        (63180, 63220, 63050, 63080),
        (63080, 63150, 62900, 63100),  # SSL sweep
        (63100, 63180, 63060, 63160),  # FVG k-1
        (63160, 63520, 63150, 63490),  # Displacement CHoCH > 63400
        (63490, 63650, 63320, 63600),  # FVG k+1 -> FVG [63180, 63320]
    ])
    if retrace_touched:
        candles.append((63600, 63610, 63230, 63260))
    else:
        candles.append((63600, 63620, 63450, 63550))  # Pending retracement above FVG

    rows = []
    start_ts = int(datetime(2026, 11, 18, 13, 30, tzinfo=timezone.utc).timestamp()) - (len(candles) - 5) * 900
    for idx, (o, h, l, c) in enumerate(candles):
        rows.append({
            "time": start_ts + idx * 900,
            "open": float(o),
            "high": float(h),
            "low": float(l),
            "close": float(c),
            "volume": 500.0,
        })
    return pd.DataFrame(rows)


def test_execution_hard_blocked():
    assert config.execution_enabled is False, "EXECUTION_ENABLED must default to False in Phase 1"
    dc = DeltaClient(DeltaConfig(env="production", api_key="k", api_secret="s"), paper_mode=True)
    for fn in (
        lambda: dc.place_order(27, 1, "buy"),
        lambda: dc.set_leverage(27, 10),
        lambda: dc.cancel_order(27, 123),
    ):
        try:
            fn()
            raise AssertionError("Expected DeltaAPIError blocking execution")
        except DeltaAPIError:
            pass

    ee = ExecutionEngine(dc)
    res = ee.execute_bracket_order(27, "long", 1, 60000.0, 62000.0)
    assert res["success"] is False
    assert ee.reconcile_position(27) is None


def test_session_and_news_filters():
    in_ldn, name_ldn = is_in_trading_session(int(datetime(2026, 11, 18, 8, 30, tzinfo=timezone.utc).timestamp()))
    assert in_ldn and name_ldn == "LONDON"

    in_ny, name_ny = is_in_trading_session(int(datetime(2026, 11, 18, 13, 30, tzinfo=timezone.utc).timestamp()))
    assert in_ny and name_ny == "NEW_YORK"

    in_asia, _ = is_in_trading_session(int(datetime(2026, 11, 18, 3, 0, tzinfo=timezone.utc).timestamp()))
    assert not in_asia

    blocked_nfp, reason_nfp = is_high_impact_news_window(int(datetime(2026, 12, 4, 13, 30, tzinfo=timezone.utc).timestamp()))
    assert blocked_nfp and "NFP" in reason_nfp

    cpi_ts = int(datetime(2026, 11, 18, 13, 30, tzinfo=timezone.utc).timestamp())
    blocked_cpi, _ = is_high_impact_news_window(cpi_ts + 600, blackout_windows="2026-11-18T13:30:00Z", blackout_minutes=30)
    assert blocked_cpi


def test_smc_bullish_setup_and_telegram_format():
    df_1h = _make_bullish_htf_df()
    df_15m = _make_bullish_15m_smc_df(retrace_touched=True)

    highs, lows = detect_swings(df_15m)
    bsl, ssl = find_liquidity_pools(highs, lows)
    assert len(bsl) > 0 and len(ssl) > 0

    strat = SmcStrategy(StrategyConfig(), RiskConfig())
    sig = strat.evaluate(df_15m, df_1h, allow_pending_zone=True)
    assert sig.action == "long", f"Expected long setup, got {sig.action}: {sig.reason}"
    assert sig.take_profit is not None and sig.tp2 is not None and sig.tp2 > sig.take_profit
    assert sig.rr_ratio is not None and sig.rr_ratio >= 2.0

    msg = TelegramNotifier.format_new_signal({
        "direction": "LONG",
        "entry_price": 60500,
        "stop_loss": 60100,
        "tp1": 61300,
        "tp2": 62000,
        "rr_ratio": 2.0,
        "reason": "SSL sweep + 15m CHoCH + FVG retest",
        "timeframe": "15m",
        "entry_zone": [60450, 60550],
    })
    assert "🟢 BTC LONG" in msg
    assert "Entry: 60,500" in msg
    assert "SL: 60,100" in msg
    assert "TP1: 61,300 | TP2: 62,000" in msg
    assert "RR: 1:2.0" in msg
    assert "Reason: SSL sweep + 15m CHoCH + FVG retest" in msg


def test_signal_lifecycle_and_stats():
    class _DummyClient:
        _btc_symbol = "BTCUSD"
        def __init__(self, df_15m, df_1h):
            self.df_15m = df_15m
            self.df_1h = df_1h
            self.ticker_price = float(df_15m["close"].iloc[-1])
        def get_btc_product_id(self):
            return 27
        def get_candles(self, symbol="BTCUSD", resolution="15m", limit=200):
            return self.df_15m if resolution == "15m" else self.df_1h
        def get_ticker(self, symbol="BTCUSD"):
            return {"mark_price": self.ticker_price}

    class _DummyNotifier(TelegramNotifier):
        def __init__(self):
            super().__init__(min_interval_seconds=0.0)
            self.messages = []
        def send_message(self, text: str, timeout: float = 10.0):
            self.messages.append(text)
            return True, "OK"

    with tempfile.TemporaryDirectory() as tmpdir:
        log_file = os.path.join(tmpdir, "signals.json")
        df_1h = _make_bullish_htf_df()
        df_15m = _make_bullish_15m_smc_df(retrace_touched=False)
        client = _DummyClient(df_15m, df_1h)
        notifier = _DummyNotifier()
        logger = SignalLogger(log_file)
        engine = SignalOnlyEngine(AppConfig(), client, logger=logger, notifier=notifier)

        # 1. Emit PENDING_ENTRY signal
        r1 = engine.run_cycle()
        assert r1["action"] == "new_signal"
        sig = r1["signal"]
        assert sig["status"] == "PENDING_ENTRY"
        assert len(notifier.messages) == 1

        # 2. No duplicate signal while active
        r2 = engine.run_cycle()
        assert r2["action"] == "monitoring_pending"
        assert len(notifier.messages) == 1

        # 3. Retrace into zone -> ENTRY_TOUCHED -> ACTIVE
        client.ticker_price = float(sig["entry_price"])
        r3 = engine.run_cycle()
        assert r3["action"] == "monitoring_active"
        assert logger.get_active_signal()["entry_touched"] is True
        assert "ENTRY ZONE TOUCHED" in notifier.messages[-1]

        # 4. TP1 hit -> TP2 hit -> closed win & stats updated
        client.ticker_price = float(sig["tp1"]) + 10.0
        r4 = engine.run_cycle()
        assert r4["event"] == "TP1_HIT"

        client.ticker_price = float(sig["tp2"]) + 10.0
        r5 = engine.run_cycle()
        assert r5["event"] == "TP2_HIT"
        assert logger.get_active_signal() is None

        stats = logger.compute_stats()
        assert stats["total_signals"] == 1
        assert stats["wins"] == 1 and stats["losses"] == 0
        assert stats["win_rate_pct"] == 100.0
        assert stats["average_rr"] >= 2.0

        # 5. Cooldown active immediately after signal resolves
        r6 = engine.run_cycle()
        assert r6["action"] == "cooldown"


def test_api_phase1_routes():
    from fastapi.testclient import TestClient
    from app.main import app

    tc = TestClient(app)
    cfg = tc.get("/config").json()
    assert cfg["execution_enabled"] is False
    assert cfg["mode"] == "SIGNAL_ONLY"
    assert "martingale" not in cfg

    for route in ("/start", "/stop", "/stop-all", "/test-entry"):
        resp = tc.post(route)
        assert resp.status_code == 403, f"Expected 403 on disabled route {route}, got {resp.status_code}"

    status = tc.get("/status").json()
    assert status["execution_enabled"] is False
    assert "wallet_balances" not in status
    assert status["account_balance"]["amount"] == 1000.0
    assert status["account_balance"]["currency"] == "INR"

    assert tc.get("/").status_code == 200
    assert tc.head("/").status_code == 200
    assert tc.get("/health").status_code == 200
    assert tc.head("/health").status_code == 200
    assert tc.get("/signals").status_code == 200
    assert tc.get("/signals/stats").status_code == 200


if __name__ == "__main__":
    test_execution_hard_blocked()
    test_session_and_news_filters()
    test_smc_bullish_setup_and_telegram_format()
    test_signal_lifecycle_and_stats()
    test_api_phase1_routes()
    print("✅ ALL PHASE 1 SIGNAL-ONLY SMC TESTS PASSED!")
