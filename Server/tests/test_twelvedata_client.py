from datetime import datetime, timezone
import json
from pathlib import Path
from unittest.mock import MagicMock

import pandas as pd
import requests

from app.config import TwelveDataConfig
from app.twelvedata_client import (
    CreditBudgetTracker,
    TwelveDataClient,
    drop_forming_candle,
    is_forex_market_open,
)


def test_forex_weekend_and_holiday_closure():
    cfg = TwelveDataConfig(api_key="test", holidays_utc=["2026-12-25"])
    # Wednesday 14:00 UTC -> OPEN
    assert is_forex_market_open(datetime(2026, 12, 9, 14, 0, tzinfo=timezone.utc), cfg)[0] is True
    # Friday 22:00 UTC -> CLOSED
    assert is_forex_market_open(datetime(2026, 12, 11, 22, 0, tzinfo=timezone.utc), cfg)[0] is False
    # Saturday -> CLOSED
    assert is_forex_market_open(datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc), cfg)[0] is False
    # Sunday 21:59 UTC -> CLOSED
    assert is_forex_market_open(datetime(2026, 12, 13, 21, 59, tzinfo=timezone.utc), cfg)[0] is False
    # Sunday 22:00 UTC -> OPEN
    assert is_forex_market_open(datetime(2026, 12, 13, 22, 0, tzinfo=timezone.utc), cfg)[0] is True
    # Configured Holiday -> CLOSED
    assert is_forex_market_open(datetime(2026, 12, 25, 10, 0, tzinfo=timezone.utc), cfg)[0] is False


def test_drop_forming_candle():
    # Two 15min bars: 10:00 (closes 10:15) and 10:15 (closes 10:30)
    t0 = int(datetime(2026, 12, 9, 10, 0, tzinfo=timezone.utc).timestamp())
    df = pd.DataFrame(
        [
            {"datetime": "2026-12-09 10:00:00", "time": t0, "open": 1.08, "high": 1.081, "low": 1.079, "close": 1.0805},
            {"datetime": "2026-12-09 10:15:00", "time": t0 + 900, "open": 1.0805, "high": 1.082, "low": 1.080, "close": 1.0815},
        ]
    )
    # At 10:20 UTC, second bar is still forming -> dropped
    now_forming = datetime(2026, 12, 9, 10, 20, tzinfo=timezone.utc).timestamp()
    closed = drop_forming_candle(df, "15min", now_ts=now_forming)
    assert len(closed) == 1
    assert int(closed["time"].iloc[-1]) == t0

    # At 10:30 UTC, second bar is closed -> kept
    now_closed = datetime(2026, 12, 9, 10, 30, tzinfo=timezone.utc).timestamp()
    closed2 = drop_forming_candle(df, "15min", now_ts=now_closed)
    assert len(closed2) == 2


def test_credit_budget_80pct_cap_single_warning_and_utc_reset(tmp_path: Path):
    warnings = []
    now_ref = [datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc).timestamp()]
    mono_ref = [100.0]

    def sleep_adv(secs):
        mono_ref[0] += secs

    tracker = CreditBudgetTracker(
        daily_limit=10,
        minute_limit=8,
        daily_budget_pct=0.80,  # safe cap = 8
        min_call_interval_sec=8.0,
        daily_price_cap=5,
        state_file=str(tmp_path / "state.json"),
        warning_callback=lambda msg: warnings.append(msg),
        clock_fn=lambda: now_ref[0],
        mono_fn=lambda: mono_ref[0],
        sleep_fn=sleep_adv,
    )

    for _ in range(8):
        ok, _ = tracker.acquire("/time_series")
        assert ok is True

    # 9th call exceeds 80% cap -> blocked + exactly 1 Telegram warning
    ok9, reason9 = tracker.acquire("/time_series")
    assert ok9 is False
    assert reason9 == "daily_80pct_budget_reached"
    assert len(warnings) == 1

    # 10th call still blocked, NO duplicate warning same UTC day
    ok10, _ = tracker.acquire("/time_series")
    assert ok10 is False
    assert len(warnings) == 1

    # Restart reloads today's credit count from state_file
    restarted = CreditBudgetTracker(
        daily_limit=10,
        minute_limit=8,
        daily_budget_pct=0.80,
        min_call_interval_sec=0.0,
        state_file=str(tmp_path / "state.json"),
        clock_fn=lambda: now_ref[0],
    )
    assert restarted.credits_today == 8

    # Next UTC day (00:00 UTC) resets counter
    now_ref[0] = datetime(2026, 12, 10, 0, 1, tzinfo=timezone.utc).timestamp()
    ok_next_day, _ = restarted.acquire("/time_series")
    assert ok_next_day is True
    assert restarted.credits_today == 1


def test_twelvedata_client_handles_429_error_json_timeout_and_cache(tmp_path: Path):
    now_wed = datetime(2026, 12, 9, 10, 35, tzinfo=timezone.utc).timestamp()
    cfg = TwelveDataConfig(api_key="demo_key", min_call_interval_sec=0.0, candle_close_buffer_sec=0)
    mock_session = MagicMock(spec=requests.Session)
    mock_session.headers = {}

    # 1) First response 429, second returns error JSON, third returns valid candles
    resp_429 = MagicMock(status_code=429, text="rate limit")
    resp_err = MagicMock(status_code=200)
    resp_err.json.return_value = {"status": "error", "code": 429, "message": "API credits limit"}
    resp_ok = MagicMock(status_code=200)
    resp_ok.json.return_value = {
        "status": "ok",
        "values": [
            {"datetime": "2026-12-09 10:30:00", "open": "1.0810", "high": "1.0820", "low": "1.0805", "close": "1.0815"},
            {"datetime": "2026-12-09 10:15:00", "open": "1.0800", "high": "1.0812", "low": "1.0798", "close": "1.0810"},
            {"datetime": "2026-12-09 10:00:00", "open": "1.0795", "high": "1.0805", "low": "1.0790", "close": "1.0800"},
        ],
    }
    mock_session.get.side_effect = [resp_429, resp_err, resp_ok]

    client = TwelveDataClient(
        cfg=cfg,
        cache_dir=str(tmp_path / "cache"),
        budget=CreditBudgetTracker(state_file=str(tmp_path / "state.json"), min_call_interval_sec=0.0, clock_fn=lambda: now_wed, sleep_fn=lambda _: None),
        session=mock_session,
        clock_fn=lambda: now_wed,
        sleep_fn=lambda _: None,
    )

    df = client.get_candles("15min")
    # 10:30 bar is forming at 10:35 -> dropped! Only 10:00 and 10:15 closed bars remain.
    assert len(df) == 2
    assert list(df["close"]) == [1.0800, 1.0810]
    assert mock_session.get.call_count == 3

    # Calling again at 10:40 without force_refresh uses cache -> 0 new HTTP calls
    df_cached = client.get_candles("15min")
    assert len(df_cached) == 2
    assert mock_session.get.call_count == 3

    # Timeout handling does not crash, returns cached candles
    mock_session.get.side_effect = requests.exceptions.Timeout("timed out")
    df_timeout = client.get_candles("15min", force_refresh=True)
    assert len(df_timeout) == 2
