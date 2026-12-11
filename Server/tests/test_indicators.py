import math
import numpy as np
import pandas as pd
import pytest

from app.indicators import (
    adx_di,
    apply_spread,
    atr,
    bollinger_bands,
    calculate_lots,
    calculate_rr,
    compute_daily_pivots,
    compute_fib_levels,
    ema,
    format_price,
    macd,
    nearest_round_levels,
    pips_between,
    rsi,
    sma,
    true_range,
)


def _sample_df(n: int = 60) -> pd.DataFrame:
    base = 1.08000 + np.linspace(0.0, 0.0060, n) + np.sin(np.arange(n) * 0.4) * 0.0008
    return pd.DataFrame(
        {
            "time": np.arange(n) * 900 + 1765411200,
            "open": base - 0.0002,
            "high": base + 0.0005,
            "low": base - 0.0005,
            "close": base,
            "volume": np.full(n, 100.0),
        }
    )


def test_pips_and_price_formatting():
    assert round(pips_between(1.08350, 1.08500), 2) == 15.0
    assert round(pips_between(1.08500, 1.08350), 2) == -15.0
    assert format_price(1.085) == "1.08500"
    assert format_price(1.123456) == "1.12346"


def test_lots_calculation_and_rounding_down():
    # Balance $6000, risk 1%, SL 15 pips, $10/pip -> 60 / 150 = 0.40 lots
    lots, risk_usd = calculate_lots(6000.0, 1.0, 15.0)
    assert lots == 0.40
    assert risk_usd == 60.0

    # Rounding DOWN check: $10,000 @ 1% / 15 pips = 100 / 150 = 0.6666 -> 0.66 (not 0.67)
    lots2, risk_usd2 = calculate_lots(10000.0, 1.0, 15.0)
    assert lots2 == 0.66
    assert risk_usd2 == 99.0

    # Zero / negative inputs
    assert calculate_lots(0, 1.0, 15.0) == (0.0, 0.0)
    assert calculate_lots(6000.0, 1.0, 0.0) == (0.0, 0.0)


def test_rr_and_spread():
    assert calculate_rr(1.08500, 1.08350, 1.08800) == 2.0
    e_buy, sl_buy = apply_spread("BUY", 1.08500, 1.08350, spread_pips=1.0)
    assert e_buy == 1.08510
    assert sl_buy == 1.08350

    e_sell, sl_sell = apply_spread("SELL", 1.08500, 1.08650, spread_pips=1.0)
    assert e_sell == 1.08500
    assert sl_sell == 1.08660


def test_sma_ema_rsi_atr_bollinger_macd_adx():
    df = _sample_df(80)
    s = sma(df["close"], 5)
    expected_last_sma = df["close"].iloc[-5:].mean()
    assert math.isclose(float(s.iloc[-1]), float(expected_last_sma), rel_tol=1e-9)

    e = ema(df["close"], 9)
    alpha = 2.0 / (9.0 + 1.0)
    manual = float(df["close"].iloc[0])
    for val in df["close"].iloc[1:]:
        manual = alpha * float(val) + (1.0 - alpha) * manual
    assert math.isclose(float(e.iloc[-1]), manual, rel_tol=1e-9)

    tr = true_range(df)
    assert float(tr.iloc[-1]) > 0
    a = atr(df, 14)
    assert float(a.iloc[-1]) > 0

    r = rsi(df["close"], 14)
    assert 0.0 <= float(r.iloc[-1]) <= 100.0
    # Monotonic uptrend -> RSI near 100
    up = pd.Series(np.linspace(1.08, 1.09, 30))
    assert float(rsi(up, 14).iloc[-1]) > 90.0

    # Bollinger uses population std dev (ddof=0)
    mid, up_b, lo_b, bw = bollinger_bands(df["close"], period=20, std_dev=2.0)
    pop_std = float(df["close"].iloc[-20:].std(ddof=0))
    assert math.isclose(float(up_b.iloc[-1]), float(mid.iloc[-1]) + 2.0 * pop_std, rel_tol=1e-9)
    assert math.isclose(float(lo_b.iloc[-1]), float(mid.iloc[-1]) - 2.0 * pop_std, rel_tol=1e-9)
    assert float(bw.iloc[-1]) > 0

    m_line, sig_line, hist = macd(df["close"], 12, 26, 9)
    assert math.isclose(float(hist.iloc[-1]), float(m_line.iloc[-1] - sig_line.iloc[-1]), rel_tol=1e-9)

    adx_s, pdi, mdi = adx_di(df, 14)
    assert 0.0 <= float(adx_s.iloc[-1]) <= 100.0
    assert float(pdi.iloc[-1]) >= 0.0 and float(mdi.iloc[-1]) >= 0.0


def test_daily_pivots_and_round_numbers():
    piv = compute_daily_pivots(prev_high=1.09000, prev_low=1.08000, prev_close=1.08500)
    assert piv.p == 1.08500
    assert piv.r1 == 1.09000
    assert piv.s1 == 1.08000
    assert piv.r2 == 1.09500
    assert piv.s2 == 1.07500
    assert piv.r3 == 1.10000
    assert piv.s3 == 1.07000

    rn = nearest_round_levels(1.08320, step_pips=50.0)
    assert 1.08000 in rn and 1.08500 in rn


def test_fibonacci_retracement():
    fib_up = compute_fib_levels(1.08000, 1.09000, trend="UP")
    assert fib_up.levels[0.5] == 1.08500
    assert fib_up.levels[0.382] == 1.08618
    assert fib_up.levels[0.618] == 1.08382
    assert fib_up.levels[0.786] == 1.08214

    fib_dn = compute_fib_levels(1.08000, 1.09000, trend="DOWN")
    assert fib_dn.levels[0.382] == 1.08382
    assert fib_dn.levels[0.618] == 1.08618
