"""
Core indicator math and EUR/USD pip/lot/spread/R:R formulas.
Implemented purely in pandas/numpy without exchange or strategy state.
"""
from __future__ import annotations

import math
from typing import Tuple
import numpy as np
import pandas as pd

PIP_SIZE: float = 0.0001
PRICE_DECIMALS: int = 5
PIP_VALUE_PER_STANDARD_LOT: float = 10.0  # $10 per pip for 1.00 EUR/USD lot (100,000 units)


def pips_between(price1: float, price2: float, pip_size: float = PIP_SIZE) -> float:
    """Signed pip difference: (price2 - price1) / pip_size."""
    return (float(price2) - float(price1)) / float(pip_size)


def pips_to_price(pips: float, pip_size: float = PIP_SIZE) -> float:
    """Convert pip distance to price delta."""
    return float(pips) * float(pip_size)


def round_price(price: float, decimals: int = PRICE_DECIMALS) -> float:
    """Round EUR/USD price to 5 decimals."""
    return round(float(price), decimals)


def format_price(price: float, decimals: int = PRICE_DECIMALS) -> str:
    """Format EUR/USD price with 5 decimal places."""
    return f"{float(price):.{decimals}f}"


def calculate_lots(
    account_balance: float,
    risk_pct: float,
    sl_pips: float,
    pip_value_per_lot: float = PIP_VALUE_PER_STANDARD_LOT,
) -> Tuple[float, float]:
    """
    Calculate position size in standard lots, rounded DOWN to 0.01 lot, and actual dollar risk.
    Formula: lots = (account_balance * (risk_pct / 100)) / (sl_pips * pip_value_per_lot)
    """
    if account_balance <= 0 or risk_pct <= 0 or sl_pips <= 0 or pip_value_per_lot <= 0:
        return 0.0, 0.0
    risk_usd_target = float(account_balance) * (float(risk_pct) / 100.0)
    raw_lots = risk_usd_target / (float(sl_pips) * float(pip_value_per_lot))
    lots = math.floor(raw_lots * 100.0 + 1e-9) / 100.0
    actual_risk_usd = round(lots * float(sl_pips) * float(pip_value_per_lot), 2)
    return round(lots, 2), actual_risk_usd


def calculate_rr(entry: float, sl: float, tp: float) -> float:
    """R:R = |TP - entry| / |entry - SL|."""
    risk = abs(float(entry) - float(sl))
    if risk <= 1e-9:
        return 0.0
    reward = abs(float(tp) - float(entry))
    return round(reward / risk, 4)


def apply_spread(
    direction: str,
    raw_entry: float,
    raw_sl: float,
    spread_pips: float = 1.0,
    pip_size: float = PIP_SIZE,
) -> Tuple[float, float]:
    """
    Apply realistic bid/ask spread to entry and SL distance.
    - BUY enters on Ask (mid + spread) and SL sits below Bid (raw_sl - 0.5*spread or full spread buffer).
      Specifically: adding spread to entry for BUY (mid + spread) and subtracting half/buffer from SL
      or widening SL by spread ensures SL distance reflects spread cost realistically.
    - SELL enters on Bid (mid) and SL is hit on Ask (raw_sl + spread).
    Here we adjust entry by +spread for BUY (Ask fill) and widen SL by spread for SELL (Ask stop trigger),
    preserving realistic spread drag on both sides.
    """
    sp = max(0.0, float(spread_pips)) * float(pip_size)
    is_buy = direction.upper() in ("BUY", "LONG")
    if is_buy:
        adj_entry = round_price(float(raw_entry) + sp)
        adj_sl = round_price(float(raw_sl))
    else:
        adj_entry = round_price(float(raw_entry))
        adj_sl = round_price(float(raw_sl) + sp)
    return adj_entry, adj_sl


def ema(series: pd.Series, length: int) -> pd.Series:
    """EMA_t = alpha * Price_t + (1 - alpha) * EMA_{t-1}, alpha = 2 / (N + 1)."""
    return series.astype(float).ewm(span=length, adjust=False).mean()


def sma(series: pd.Series, length: int) -> pd.Series:
    """SMA_N = sum of last N closes / N."""
    return series.astype(float).rolling(window=length).mean()


def true_range(df: pd.DataFrame) -> pd.Series:
    """True Range = max(H-L, |H-prevC|, |L-prevC|)."""
    high = df["high"].astype(float)
    low = df["low"].astype(float)
    prev_close = df["close"].astype(float).shift(1)
    return pd.concat(
        [
            (high - low).abs(),
            (high - prev_close).abs(),
            (low - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)


def atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    """ATR = Wilder average (alpha = 1/N) of True Range."""
    tr = true_range(df)
    return tr.ewm(alpha=1.0 / period, adjust=False).mean()


def rsi(series: pd.Series, period: int = 14) -> pd.Series:
    """RSI = 100 - 100/(1+RS), Wilder smoothing (alpha = 1/period)."""
    s = series.astype(float)
    delta = s.diff()
    gain = delta.clip(lower=0.0)
    loss = -delta.clip(upper=0.0)
    avg_gain = gain.ewm(alpha=1.0 / period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1.0 / period, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0.0, np.nan)
    out = 100.0 - (100.0 / (1.0 + rs))
    # Where avg_loss == 0 and avg_gain > 0 -> 100; where both == 0 -> 50
    both_zero = (avg_gain == 0.0) & (avg_loss == 0.0)
    only_loss_zero = (avg_loss == 0.0) & (avg_gain > 0.0)
    out = out.where(~only_loss_zero, 100.0)
    out = out.where(~both_zero, 50.0)
    return out.fillna(50.0)


def bollinger_bands(
    series: pd.Series,
    period: int = 20,
    std_dev: float = 2.0,
) -> Tuple[pd.Series, pd.Series, pd.Series, pd.Series]:
    """
    Bollinger Bands using population standard deviation (ddof=0):
    middle = SMA20; upper/lower = middle +/- 2 * pop_std.
    Returns (middle, upper, lower, bandwidth).
    """
    s = series.astype(float)
    middle = sma(s, period)
    pop_std = s.rolling(window=period).std(ddof=0)
    upper = middle + (std_dev * pop_std)
    lower = middle - (std_dev * pop_std)
    bandwidth = (upper - lower) / middle.replace(0.0, np.nan)
    return middle, upper, lower, bandwidth


def macd(
    series: pd.Series,
    fast_period: int = 12,
    slow_period: int = 26,
    signal_period: int = 9,
) -> Tuple[pd.Series, pd.Series, pd.Series]:
    """
    MACD = EMA12 - EMA26; signal = EMA9 of MACD; histogram = MACD - signal.
    Returns (macd_line, signal_line, histogram).
    """
    s = series.astype(float)
    macd_line = ema(s, fast_period) - ema(s, slow_period)
    signal_line = ema(macd_line, signal_period)
    histogram = macd_line - signal_line
    return macd_line, signal_line, histogram


def adx_di(df: pd.DataFrame, period: int = 14) -> Tuple[pd.Series, pd.Series, pd.Series]:
    """
    Average Directional Index ADX(14) with +DI and -DI using Wilder smoothing.
    Returns (adx_series, plus_di_series, minus_di_series).
    """
    high = df["high"].astype(float)
    low = df["low"].astype(float)
    tr = true_range(df)

    up_move = high.diff()
    down_move = -low.diff()

    plus_dm = pd.Series(
        np.where((up_move > down_move) & (up_move > 0.0), up_move, 0.0),
        index=df.index,
        dtype=float,
    )
    minus_dm = pd.Series(
        np.where((down_move > up_move) & (down_move > 0.0), down_move, 0.0),
        index=df.index,
        dtype=float,
    )

    tr_smoothed = tr.ewm(alpha=1.0 / period, adjust=False).mean()
    plus_di = 100.0 * (plus_dm.ewm(alpha=1.0 / period, adjust=False).mean() / tr_smoothed.replace(0.0, np.nan))
    minus_di = 100.0 * (minus_dm.ewm(alpha=1.0 / period, adjust=False).mean() / tr_smoothed.replace(0.0, np.nan))

    dx = 100.0 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0.0, np.nan)
    adx_series = dx.ewm(alpha=1.0 / period, adjust=False).mean().fillna(0.0)
    return adx_series, plus_di.fillna(0.0), minus_di.fillna(0.0)


def adx(df: pd.DataFrame, period: int = 14) -> pd.Series:
    """Average Directional Index (ADX)."""
    adx_series, _, _ = adx_di(df, period=period)
    return adx_series


def donchian_channels(df: pd.DataFrame, period: int = 20) -> Tuple[pd.Series, pd.Series, pd.Series]:
    """Returns (upper_channel, lower_channel, middle_channel)."""
    upper = df["high"].astype(float).rolling(window=period).max()
    lower = df["low"].astype(float).rolling(window=period).min()
    middle = (upper + lower) / 2.0
    return upper, lower, middle


def supertrend(df: pd.DataFrame, period: int = 10, multiplier: float = 3.0) -> Tuple[pd.Series, pd.Series]:
    """Returns (supertrend_line, direction (+1 bullish, -1 bearish))."""
    hl2 = (df["high"].astype(float) + df["low"].astype(float)) / 2.0
    atr_val = atr(df, period)
    upper_basic = hl2 + (multiplier * atr_val)
    lower_basic = hl2 - (multiplier * atr_val)

    close = df["close"].astype(float)
    n = len(df)
    st = np.zeros(n)
    dir_arr = np.ones(n)

    upper_final = upper_basic.copy()
    lower_final = lower_basic.copy()

    for i in range(1, n):
        if close.iloc[i] > upper_final.iloc[i - 1]:
            dir_arr[i] = 1
        elif close.iloc[i] < lower_final.iloc[i - 1]:
            dir_arr[i] = -1
        else:
            dir_arr[i] = dir_arr[i - 1]
            if dir_arr[i] == 1 and lower_final.iloc[i] < lower_final.iloc[i - 1]:
                lower_final.iloc[i] = lower_final.iloc[i - 1]
            if dir_arr[i] == -1 and upper_final.iloc[i] > upper_final.iloc[i - 1]:
                upper_final.iloc[i] = upper_final.iloc[i - 1]

        st[i] = lower_final.iloc[i] if dir_arr[i] == 1 else upper_final.iloc[i]

    return pd.Series(st, index=df.index), pd.Series(dir_arr, index=df.index)


def rolling_percentile(series: pd.Series, window: int = 100) -> pd.Series:
    """Calculates the rolling percentile rank (0-100) of the current value in the window."""
    n = len(series)
    if n < window or window <= 0:
        return pd.Series(50.0, index=series.index)

    arr = series.to_numpy(dtype=float, copy=False)
    out = np.full(n, 50.0, dtype=float)
    windows = np.lib.stride_tricks.sliding_window_view(arr, window)
    last_vals = windows[:, -1][:, None]
    valid = ~np.isnan(windows)
    counts = valid.sum(axis=1)
    less = (windows < last_vals).sum(axis=1)
    equal = (windows == last_vals).sum(axis=1)
    with np.errstate(invalid="ignore", divide="ignore"):
        pct = np.where(
            (~np.isnan(last_vals[:, 0])) & (counts > 0),
            (less + 0.5 * (equal + 1.0)) / counts * 100.0,
            50.0,
        )
    out[window - 1 :] = pct
    return pd.Series(out, index=series.index)


def ema_slope_pct(series: pd.Series, length: int, lookback: int = 3) -> float:
    e = ema(series, length)
    if len(e) < lookback + 1 or e.iloc[-1 - lookback] == 0:
        return 0.0
    return float((e.iloc[-1] - e.iloc[-1 - lookback]) / e.iloc[-1 - lookback] * 100.0)


def crossover(fast: pd.Series, slow: pd.Series) -> bool:
    if len(fast) < 2 or len(slow) < 2:
        return False
    return bool(fast.iloc[-2] <= slow.iloc[-2] and fast.iloc[-1] > slow.iloc[-1])


def crossunder(fast: pd.Series, slow: pd.Series) -> bool:
    if len(fast) < 2 or len(slow) < 2:
        return False
    return bool(fast.iloc[-2] >= slow.iloc[-2] and fast.iloc[-1] < slow.iloc[-1])
