"""
Strategy 2: EMA Trend Pullback (15m entries, 1h bias).
- 1h bias: EMA50 > EMA200 and close > EMA50 = bullish (mirror = bearish).
- Skip if 1h EMA50/200 are nearly flat or converged.
- Skip if 15m price crossed EMA21 > 3 times in last 20 candles (chop filter).
- Entry on 15m: pullback to EMA21 or 38.2%-61.8% Fibonacci zone of last swing,
  followed by bullish candle close and EMA9 > EMA21 (mirror for sell).
- SL: beyond pullback swing low/high +/- 0.25 * ATR(14) (+ spread).
- TP: 2R or previous swing high/low.
"""
from __future__ import annotations

from typing import Optional
import pandas as pd

from app.config import EmaPullbackConfig, InstrumentConfig
from app.indicators.core import (
    apply_spread,
    atr,
    ema,
    pips_between,
    pips_to_price,
    round_price,
)
from app.indicators.fibonacci import find_latest_swing_fib, is_in_fib_zone
from app.strategies.base import StrategyCandidate, build_candidate


def _count_ema_crosses(close: pd.Series, ema_line: pd.Series, window: int = 20) -> int:
    if len(close) < window + 1 or len(ema_line) < window + 1:
        return 0
    diff = (close - ema_line).iloc[-(window + 1) :]
    signs = (diff >= 0).astype(int)
    return int((signs.diff().abs() == 1).sum())


class EmaPullbackStrategy:
    name = "EMA Trend Pullback"

    def __init__(
        self,
        cfg: Optional[EmaPullbackConfig] = None,
        inst: Optional[InstrumentConfig] = None,
    ):
        self.cfg = cfg or EmaPullbackConfig()
        self.inst = inst or InstrumentConfig()

    def evaluate(
        self,
        df_15m: pd.DataFrame,
        df_1h: Optional[pd.DataFrame] = None,
        min_rr: float = 1.5,
    ) -> Optional[StrategyCandidate]:
        if not self.cfg.enabled:
            return None
        if df_15m is None or len(df_15m) < 45 or df_1h is None or len(df_1h) < 55:
            return None

        # 1. 1h bias: EMA50 vs EMA200 (fallback to shorter if <200 bars, though 300 bars fetched)
        h_close = df_1h["close"].astype(float)
        h_ema50 = ema(h_close, self.cfg.htf_ema_fast)
        h_ema200 = ema(h_close, self.cfg.htf_ema_slow)
        e50_now = float(h_ema50.iloc[-1])
        e200_now = float(h_ema200.iloc[-1])
        h_price = float(h_close.iloc[-1])

        sep_pips = abs(pips_between(e50_now, e200_now, self.inst.pip_size))
        slope_pips = abs(pips_between(float(h_ema50.iloc[-6]), e50_now, self.inst.pip_size)) if len(h_ema50) >= 6 else 0.0
        if sep_pips < self.cfg.min_htf_ema_sep_pips or slope_pips < self.cfg.min_htf_slope_pips:
            return None

        if e50_now > e200_now and h_price > e50_now:
            bias = "BUY"
            htf_bias = "BULLISH"
        elif e50_now < e200_now and h_price < e50_now:
            bias = "SELL"
            htf_bias = "BEARISH"
        else:
            return None

        # 2. 15m Chop filter: <= 3 crosses of EMA21 in last 20 bars
        close_15 = df_15m["close"].astype(float)
        open_15 = df_15m["open"].astype(float)
        high_15 = df_15m["high"].astype(float)
        low_15 = df_15m["low"].astype(float)

        ema9 = ema(close_15, self.cfg.ema_fast)
        ema21 = ema(close_15, self.cfg.ema_slow)

        crosses = _count_ema_crosses(close_15, ema21, window=20)
        if crosses > self.cfg.max_ema21_crosses_20:
            return None

        e9_now, e21_now = float(ema9.iloc[-1]), float(ema21.iloc[-1])
        e9_prev, e21_prev = float(ema9.iloc[-2]), float(ema21.iloc[-2])

        c_now, o_now = float(close_15.iloc[-1]), float(open_15.iloc[-1])
        h_now, l_now = float(high_15.iloc[-1]), float(low_15.iloc[-1])
        l_prev, h_prev = float(low_15.iloc[-2]), float(high_15.iloc[-2])
        e21_prev_val = float(ema21.iloc[-2])

        tol = pips_to_price(self.cfg.pullback_tolerance_pips, self.inst.pip_size)
        atr_val = float(atr(df_15m, 14).iloc[-1])
        if atr_val <= 0:
            return None

        fib = find_latest_swing_fib(
            df_15m.iloc[:-1],
            trend="UP" if bias == "BUY" else "DOWN",
            lookback=35,
        )

        # Pullback check on current or previous bar
        if bias == "BUY":
            if not (e9_now > e21_now and c_now > o_now and c_now > e21_now):
                return None
            pulled_to_ema = (l_now <= e21_now + tol) or (l_prev <= e21_prev_val + tol)
            pulled_to_fib = is_in_fib_zone(min(l_now, l_prev), max(h_now, float(high_15.iloc[-2])), fib, tolerance=tol)
            if not (pulled_to_ema or pulled_to_fib):
                return None
            # Confirmation: fresh cross OR bounce close above EMA9 after pullback
            cross_ok = (e9_prev <= e21_prev and e9_now > e21_now) or (c_now > e9_now and l_now <= e21_now + tol) or pulled_to_fib
            if not cross_ok:
                return None

            pullback_low = float(low_15.iloc[-6:].min())
            raw_sl = pullback_low - self.cfg.sl_atr_buffer * atr_val
            entry, sl = apply_spread("BUY", c_now, raw_sl, self.inst.spread_pips, self.inst.pip_size)
            risk_dist = entry - sl
            if risk_dist <= 0:
                return None
            prev_swing_high = float(high_15.iloc[-30:-1].max())
            tp_2r = entry + self.cfg.tp_rr * risk_dist
            tp1 = entry + max(min_rr, 1.5) * risk_dist
            tp2 = max(tp_2r, prev_swing_high)
            swing_ref = pullback_low
            via = "EMA21" if pulled_to_ema else "Fib 38.2-61.8%"
            reason = f"1h bullish bias + 15m pullback to {via} + EMA9>EMA21 confirmation"
        else:
            if not (e9_now < e21_now and c_now < o_now and c_now < e21_now):
                return None
            pulled_to_ema = (h_now >= e21_now - tol) or (h_prev >= e21_prev_val - tol)
            pulled_to_fib = is_in_fib_zone(min(l_now, l_prev), max(h_now, h_prev), fib, tolerance=tol)
            if not (pulled_to_ema or pulled_to_fib):
                return None
            cross_ok = (e9_prev >= e21_prev and e9_now < e21_now) or (c_now < e9_now and h_now >= e21_now - tol) or pulled_to_fib
            if not cross_ok:
                return None

            pullback_high = float(high_15.iloc[-6:].max())
            raw_sl = pullback_high + self.cfg.sl_atr_buffer * atr_val
            entry, sl = apply_spread("SELL", c_now, raw_sl, self.inst.spread_pips, self.inst.pip_size)
            risk_dist = sl - entry
            if risk_dist <= 0:
                return None
            prev_swing_low = float(low_15.iloc[-30:-1].min())
            tp_2r = entry - self.cfg.tp_rr * risk_dist
            tp1 = entry - max(min_rr, 1.5) * risk_dist
            tp2 = min(tp_2r, prev_swing_low)
            swing_ref = pullback_high
            via = "EMA21" if pulled_to_ema else "Fib 38.2-61.8%"
            reason = f"1h bearish bias + 15m pullback to {via} + EMA9<EMA21 confirmation"

        bar_ts = int(df_15m["time"].iloc[-1]) if "time" in df_15m.columns else 0
        return build_candidate(
            strategy=self.name,
            direction=bias,  # type: ignore[arg-type]
            entry=entry,
            sl=sl,
            tp1=tp1,
            tp2=tp2,
            timeframe=self.cfg.timeframe,
            setup_bar_ts=bar_ts,
            setup_swing_price=swing_ref,
            reason=reason,
            htf_bias=htf_bias,
            metadata={
                "ema9": round_price(e9_now),
                "ema21": round_price(e21_now),
                "htf_ema50": round_price(e50_now),
                "htf_ema200": round_price(e200_now),
                "chop_crosses_20": crosses,
                "fib_hit": pulled_to_fib,
            },
            pip_size=self.inst.pip_size,
        )
