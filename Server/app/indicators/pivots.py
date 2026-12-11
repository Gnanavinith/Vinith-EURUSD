"""
Daily Pivot Points (Classic Floor Pivots) and Round-Number Psychological Levels for EUR/USD.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import math
from typing import Dict, List, Optional, Tuple
import pandas as pd

from app.indicators.core import PIP_SIZE, round_price


@dataclass
class DailyPivots:
    p: float
    r1: float
    r2: float
    r3: float
    s1: float
    s2: float
    s3: float

    def as_dict(self) -> Dict[str, float]:
        return {
            "P": self.p,
            "R1": self.r1,
            "R2": self.r2,
            "R3": self.r3,
            "S1": self.s1,
            "S2": self.s2,
            "S3": self.s3,
        }

    def ordered_levels(self) -> List[Tuple[str, float]]:
        return [
            ("S3", self.s3),
            ("S2", self.s2),
            ("S1", self.s1),
            ("P", self.p),
            ("R1", self.r1),
            ("R2", self.r2),
            ("R3", self.r3),
        ]


def compute_daily_pivots(prev_high: float, prev_low: float, prev_close: float) -> DailyPivots:
    """
    Classic floor pivot formula from previous day's H, L, C:
      P = (H + L + C) / 3
      R1 = 2P - L, S1 = 2P - H
      R2 = P + (H - L), S2 = P - (H - L)
      R3 = H + 2(P - L), S3 = L - 2(H - P)
    """
    h = float(prev_high)
    l = float(prev_low)
    c = float(prev_close)
    p = (h + l + c) / 3.0
    r1 = 2.0 * p - l
    s1 = 2.0 * p - h
    r2 = p + (h - l)
    s2 = p - (h - l)
    r3 = h + 2.0 * (p - l)
    s3 = l - 2.0 * (h - p)
    return DailyPivots(
        p=round_price(p),
        r1=round_price(r1),
        r2=round_price(r2),
        r3=round_price(r3),
        s1=round_price(s1),
        s2=round_price(s2),
        s3=round_price(s3),
    )


def get_previous_day_hlc(
    df_15m: Optional[pd.DataFrame] = None,
    df_1d: Optional[pd.DataFrame] = None,
    current_ts: Optional[int] = None,
) -> Optional[Tuple[float, float, float]]:
    """
    Extract the previous completed UTC day's (high, low, close).
    Prefers df_1d if available; falls back to grouping intraday df_15m by UTC date.
    """
    if df_1d is not None and not df_1d.empty:
        if current_ts is not None and "time" in df_1d.columns:
            curr_date = datetime.fromtimestamp(int(current_ts), tz=timezone.utc).date()
            prev_rows = df_1d[
                df_1d["time"].apply(lambda t: datetime.fromtimestamp(int(t), tz=timezone.utc).date() < curr_date)
            ]
            if not prev_rows.empty:
                row = prev_rows.iloc[-1]
                return float(row["high"]), float(row["low"]), float(row["close"])
        elif len(df_1d) >= 2:
            row = df_1d.iloc[-2]
            return float(row["high"]), float(row["low"]), float(row["close"])
        elif len(df_1d) == 1:
            row = df_1d.iloc[0]
            return float(row["high"]), float(row["low"]), float(row["close"])

    if df_15m is not None and not df_15m.empty and "time" in df_15m.columns:
        ts_ref = int(current_ts) if current_ts is not None else int(df_15m["time"].iloc[-1])
        curr_date = datetime.fromtimestamp(ts_ref, tz=timezone.utc).date()
        dates = df_15m["time"].apply(lambda t: datetime.fromtimestamp(int(t), tz=timezone.utc).date())
        prev_df = df_15m[dates < curr_date]
        if prev_df.empty:
            return None
        prev_date = dates[dates < curr_date].iloc[-1]
        day_df = df_15m[dates == prev_date]
        if day_df.empty:
            return None
        return float(day_df["high"].max()), float(day_df["low"].min()), float(day_df["close"].iloc[-1])

    return None


def nearest_round_levels(price: float, step_pips: float = 50.0, count_each_side: int = 3) -> List[float]:
    """
    Generate round-number psychological levels (e.g. x.xx00 and x.xx50 for step_pips=50)
    around the current price.
    """
    step = float(step_pips) * PIP_SIZE
    if step <= 0:
        return []
    base = math.floor(float(price) / step) * step
    levels: List[float] = []
    for k in range(-count_each_side, count_each_side + 2):
        levels.append(round_price(base + k * step))
    return sorted(set(levels))


def all_key_levels(
    price: float,
    pivots: Optional[DailyPivots] = None,
    round_step_pips: float = 50.0,
) -> List[Tuple[str, float]]:
    """Return labeled key levels combining daily pivots and 50-pip round numbers."""
    out: List[Tuple[str, float]] = []
    if pivots is not None:
        out.extend(pivots.ordered_levels())
    for lvl in nearest_round_levels(price, step_pips=round_step_pips, count_each_side=3):
        out.append((f"RN_{lvl:.4f}", lvl))
    return sorted(out, key=lambda x: x[1])
