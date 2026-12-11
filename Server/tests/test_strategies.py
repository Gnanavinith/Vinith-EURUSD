from datetime import datetime, timedelta, timezone
import numpy as np
import pandas as pd

from app.config import (
    EmaPullbackConfig,
    HarmonicsConfig,
    InstrumentConfig,
    LondonBreakoutConfig,
    MacdEmaConfig,
    PivotRoundConfig,
    RsiBbReversionConfig,
    SmcConfig,
)
from app.indicators.pivots import compute_daily_pivots
from app.strategies.ema_pullback import EmaPullbackStrategy
from app.strategies.harmonics import HarmonicsStrategy
from app.strategies.london_breakout import LondonBreakoutStrategy
from app.strategies.macd_ema import MacdEmaStrategy
from app.strategies.pivot_round import PivotRoundStrategy
from app.strategies.rsi_bb_reversion import RsiBbReversionStrategy
from app.strategies.smc import SmcStrategy


def _make_bars(start_dt: datetime, interval_sec: int, rows: list[tuple[float, float, float, float]]) -> pd.DataFrame:
    data = []
    for idx, (o, h, l, c) in enumerate(rows):
        t = int((start_dt + timedelta(seconds=idx * interval_sec)).timestamp())
        data.append({"time": t, "open": o, "high": h, "low": l, "close": c, "volume": 100.0})
    return pd.DataFrame(data)


def test_london_breakout_buy_and_filters():
    # Use winter date (UTC == Europe/London)
    day = datetime(2026, 12, 9, 0, 0, tzinfo=timezone.utc)
    rows = []
    # 00:00..06:45 UTC (28 bars): range 1.08000 to 1.08200 (20 pips -> inside [12, 45])
    for i in range(28):
        rows.append((1.08050, 1.08200 if i == 10 else 1.08150, 1.08000 if i == 5 else 1.08020, 1.08100))
    # 07:00..07:45 UTC (4 bars)
    for _ in range(4):
        rows.append((1.08100, 1.08180, 1.08050, 1.08120))
    # 08:00 UTC (London open): closes at 1.08230 (> 1.08200 + 2 pips = 1.08220)
    rows.append((1.08150, 1.08250, 1.08140, 1.08230))

    df = _make_bars(day, 900, rows)
    strat = LondonBreakoutStrategy(LondonBreakoutConfig(), InstrumentConfig(spread_pips=1.0))
    cand = strat.evaluate(df)
    assert cand is not None
    assert cand.direction == "BUY"
    assert cand.strategy == "London Breakout"
    assert cand.sl == 1.08000

    # Second call same day -> blocked (one breakout trade per day)
    assert strat.evaluate(df) is None

    # Too narrow range (< 12 pips) -> skipped
    narrow_rows = [(1.08020, 1.08060, 1.08000, 1.08040)] * 32 + [(1.08040, 1.08100, 1.08030, 1.08090)]
    df_narrow = _make_bars(day, 900, narrow_rows)
    assert LondonBreakoutStrategy(LondonBreakoutConfig()).evaluate(df_narrow) is None


def test_ema_pullback_buy_and_chop_filter():
    start = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
    # 1h uptrend: 220 bars rising steadily so EMA50 > EMA200 and close > EMA50
    h_rows = []
    for i in range(220):
        p = 1.07000 + i * 0.00010
        h_rows.append((p - 0.0002, p + 0.0003, p - 0.0003, p))
    df_1h = _make_bars(start, 3600, h_rows)

    # 15m steady uptrend followed by pullback touching EMA21 and bullish close
    m_rows = []
    for i in range(60):
        p = 1.08500 + i * 0.00012
        m_rows.append((p - 0.00015, p + 0.00025, p - 0.00020, p))
    # Pullback bar dipping to EMA21 zone then bouncing bullish
    last_c = m_rows[-1][3]
    m_rows.append((last_c, last_c + 0.00010, last_c - 0.00110, last_c - 0.00070))
    m_rows.append((last_c - 0.00070, last_c + 0.00040, last_c - 0.00120, last_c + 0.00030))
    df_15m = _make_bars(start, 900, m_rows)

    strat = EmaPullbackStrategy(EmaPullbackConfig(), InstrumentConfig())
    cand = strat.evaluate(df_15m, df_1h=df_1h)
    assert cand is not None
    assert cand.direction == "BUY"
    assert cand.strategy == "EMA Trend Pullback"

    # Chop filter: alternating closes across EMA21 (> 3 crosses in 20 bars) -> skipped
    chop_rows = list(m_rows[:-20])
    mid_p = chop_rows[-1][3]
    for i in range(20):
        p = mid_p + (0.00080 if i % 2 == 0 else -0.00080)
        chop_rows.append((mid_p, max(mid_p, p) + 0.0001, min(mid_p, p) - 0.0001, p))
    df_chop = _make_bars(start, 900, chop_rows)
    assert strat.evaluate(df_chop, df_1h=df_1h) is None


def test_rsi_bb_mean_reversion_buy():
    start = datetime(2026, 12, 9, 8, 0, tzinfo=timezone.utc)
    # Tight ranging market (ADX < 20)
    rows = []
    for i in range(40):
        p = 1.08500 + (0.00010 if i % 2 == 0 else -0.00010)
        rows.append((1.08500, p + 0.00008, p - 0.00008, p))
    # Gradual oversold drop below lower BB & RSI < 30, then closes back inside lower BB
    for c in (1.08460, 1.08420, 1.08380, 1.08340, 1.08300):
        rows.append((c + 0.00030, c + 0.00035, c - 0.00005, c))
    rows.append((1.08300, 1.08365, 1.08298, 1.08355))
    df = _make_bars(start, 900, rows)

    strat = RsiBbReversionStrategy(RsiBbReversionConfig(), InstrumentConfig())
    cand = strat.evaluate(df)
    assert cand is not None
    assert cand.direction == "BUY"
    assert cand.allow_counter_trend is True


def test_pivot_and_round_number_rejection():
    prev_day = datetime(2026, 12, 8, 0, 0, tzinfo=timezone.utc)
    df_1d = _make_bars(prev_day, 86400, [(1.08200, 1.09000, 1.08000, 1.08500)])
    # Pivot P = 1.08500 (also round number 1.08500!)
    piv = compute_daily_pivots(1.09000, 1.08000, 1.08500)
    assert piv.p == 1.08500

    curr_day = datetime(2026, 12, 9, 8, 30, tzinfo=timezone.utc)
    rows = [(1.08600, 1.08650, 1.08550, 1.08580)] * 10
    # Bullish wick rejection at P=1.08500 (lower wick 10 pips > 50% of 4-pip body)
    rows.append((1.08530, 1.08580, 1.08485, 1.08570))
    df_15m = _make_bars(curr_day, 900, rows)

    strat = PivotRoundStrategy(PivotRoundConfig(), InstrumentConfig())
    cand = strat.evaluate(df_15m, df_1d=df_1d)
    assert cand is not None
    assert cand.direction == "BUY"
    assert cand.strategy == "Pivot + Round Number"


def test_macd_ema_1h_trend_crossover():
    start = datetime(2026, 11, 20, 0, 0, tzinfo=timezone.utc)
    # Rising series -> pause/dip -> fresh bullish acceleration so MACD crosses > signal while MACD > 0 & price > EMA50
    closes = list(np.linspace(1.06000, 1.08600, 65))
    closes += [1.08550, 1.08500, 1.08460, 1.08430, 1.08410, 1.08490, 1.08620, 1.08780, 1.08950, 1.09120]
    rows = [(c - 0.0003, c + 0.0005, c - 0.0005, c) for c in closes]
    df_1h = _make_bars(start, 3600, rows)

    strat = MacdEmaStrategy(MacdEmaConfig(), InstrumentConfig())
    # Check across the last few bars in case the exact cross bar happened at -2 or -1
    triggered = None
    for end in range(len(df_1h) - 4, len(df_1h) + 1):
        res = strat.evaluate(df_1h.iloc[:end])
        if res is not None:
            triggered = res
            break
    assert triggered is not None
    assert triggered.direction == "BUY"
    assert triggered.rr >= 2.0


def test_smc_eurusd_pipeline_and_harmonics_disabled_by_default():
    # Harmonics off by default
    h_strat = HarmonicsStrategy(HarmonicsConfig())
    assert h_strat.cfg.enabled is False
    assert h_strat.evaluate(_make_bars(datetime(2026, 12, 9, 8, 0, tzinfo=timezone.utc), 900, [(1.08, 1.081, 1.079, 1.08)] * 50)) is None

    # SMC setup on EUR/USD (1h bullish bias + SSL sweep + CHoCH + FVG retest)
    start_1h = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
    h_rows = [(1.07000 + i * 0.00015, 1.07040 + i * 0.00015, 1.06970 + i * 0.00015, 1.07020 + i * 0.00015) for i in range(60)]
    df_1h = _make_bars(start_1h, 3600, h_rows)

    start_15m = datetime(2026, 12, 9, 4, 0, tzinfo=timezone.utc)
    # Build >= 40 bars with clear swing low (SSL), swing high, SSL sweep, displacement FVG+BOS, and retest
    m_rows = []
    for i in range(45):
        base = 1.08500
        if i == 23:
            m_rows.append((1.08460, 1.08480, 1.08400, 1.08450))  # swing low SSL at 1.08400
        elif i == 30:
            m_rows.append((1.08520, 1.08600, 1.08510, 1.08580))  # swing high at 1.08600
        elif i == 37:
            m_rows.append((1.08440, 1.08460, 1.08370, 1.08420))  # sweep below 1.08400, close back > 1.08400
        elif i == 38:
            m_rows.append((1.08420, 1.08500, 1.08415, 1.08495))
        elif i == 39:
            m_rows.append((1.08495, 1.08630, 1.08490, 1.08620))  # BOS > 1.08600 + FVG [1.08460, 1.08490]
        elif i == 44:
            m_rows.append((1.08520, 1.08540, 1.08475, 1.08530))  # retest into FVG
        else:
            m_rows.append((base, base + 0.00030, base - 0.00030, base + 0.00010))
    df_15m = _make_bars(start_15m, 900, m_rows)

    smc = SmcStrategy(SmcConfig(swing_length=3), inst_cfg=InstrumentConfig())
    cand = smc.evaluate_candidate(df_15m, df_1h=df_1h)
    assert cand is not None
    assert cand.direction == "BUY"
    assert cand.rr >= 2.0
