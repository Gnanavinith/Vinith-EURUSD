"""
Fibonacci Retracement support module for EMA Trend Pullback and SMC strategies,
plus Confluence scoring.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Literal, Optional, Tuple
import pandas as pd

from app.indicators.core import round_price

FIB_RATIOS: Tuple[float, ...] = (0.382, 0.5, 0.618, 0.786)


@dataclass
class FibLevels:
    trend: Literal["UP", "DOWN"]
    swing_low: float
    swing_high: float
    levels: Dict[float, float]

    def zone_382_618(self) -> Tuple[float, float]:
        a = self.levels[0.382]
        b = self.levels[0.618]
        return min(a, b), max(a, b)


def compute_fib_levels(
    swing_low: float,
    swing_high: float,
    trend: Literal["UP", "DOWN"] = "UP",
) -> FibLevels:
    """
    For uptrend (swing low L to swing high H):
        level = H - ratio * (H - L)
    For downtrend (mirror):
        level = L + ratio * (H - L)
    for ratios 0.382, 0.5, 0.618, 0.786.
    """
    low = float(swing_low)
    high = float(swing_high)
    span = max(0.0, high - low)
    levels: Dict[float, float] = {}
    for ratio in FIB_RATIOS:
        if trend == "UP":
            levels[ratio] = round_price(high - ratio * span)
        else:
            levels[ratio] = round_price(low + ratio * span)
    return FibLevels(
        trend=trend,
        swing_low=round_price(low),
        swing_high=round_price(high),
        levels=levels,
    )


def find_latest_swing_fib(
    df: pd.DataFrame,
    trend: Literal["UP", "DOWN"],
    lookback: int = 40,
) -> Optional[FibLevels]:
    """Compute Fibonacci retracement levels from the recent lookback swing high/low."""
    if df is None or len(df) < 10:
        return None
    window = df.iloc[-lookback:] if len(df) > lookback else df
    swing_high = float(window["high"].max())
    swing_low = float(window["low"].min())
    if swing_high <= swing_low:
        return None
    return compute_fib_levels(swing_low=swing_low, swing_high=swing_high, trend=trend)


def is_in_fib_zone(
    price_low: float,
    price_high: float,
    fib: Optional[FibLevels],
    tolerance: float = 0.0002,
) -> bool:
    """Return True if bar [price_low, price_high] touches the 38.2%-61.8% retracement zone."""
    if fib is None:
        return False
    z_low, z_high = fib.zone_382_618()
    return float(price_low) <= (z_high + tolerance) and float(price_high) >= (z_low - tolerance)
