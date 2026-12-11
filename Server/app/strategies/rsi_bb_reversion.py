"""
Strategy 3: RSI + Bollinger Mean Reversion (range days only, 15m).
- Only when ADX(14) < 20 on 15m.
- Buy: previous candle closed below lower BB (SMA20 - 2*pop_std) AND RSI(14) < 30,
  then current candle closes back inside the band. (Mirror for Sell with 70.)
- SL: beyond band extreme +/- 0.25 * ATR(14) (+ spread).
- TP1 = middle band (SMA20), TP2 = opposite band.
- Skip before high-impact news.
"""
from __future__ import annotations

from typing import Dict, List, Optional
import pandas as pd

from app.config import InstrumentConfig, RsiBbReversionConfig
from app.indicators.core import adx, apply_spread, atr, bollinger_bands, calculate_rr, round_price, rsi
from app.strategies.base import StrategyCandidate, build_candidate, is_news_blackout


class RsiBbReversionStrategy:
    name = "RSI + Bollinger Reversion"

    def __init__(
        self,
        cfg: Optional[RsiBbReversionConfig] = None,
        inst: Optional[InstrumentConfig] = None,
    ):
        self.cfg = cfg or RsiBbReversionConfig()
        self.inst = inst or InstrumentConfig()

    def evaluate(
        self,
        df_15m: pd.DataFrame,
        news_events: Optional[List[Dict[str, str]]] = None,
        news_blackout_minutes: int = 30,
        min_rr: float = 1.5,
    ) -> Optional[StrategyCandidate]:
        if not self.cfg.enabled or df_15m is None or len(df_15m) < 30:
            return None

        bar_ts = int(df_15m["time"].iloc[-1]) if "time" in df_15m.columns else 0
        if bar_ts > 0:
            blocked, _ = is_news_blackout(bar_ts, events=news_events, blackout_minutes=news_blackout_minutes)
            if blocked:
                return None

        adx_val = float(adx(df_15m, 14).iloc[-1])
        if adx_val >= self.cfg.max_adx:
            return None

        close = df_15m["close"].astype(float)
        rsi_s = rsi(close, self.cfg.rsi_period)
        mid_s, upper_s, lower_s, _ = bollinger_bands(close, period=self.cfg.bb_period, std_dev=self.cfg.bb_std)
        atr_val = float(atr(df_15m, 14).iloc[-1])
        if atr_val <= 0:
            return None

        c_prev, c_now = float(close.iloc[-2]), float(close.iloc[-1])
        rsi_prev = float(rsi_s.iloc[-2])
        u_prev, u_now = float(upper_s.iloc[-2]), float(upper_s.iloc[-1])
        l_prev, l_now = float(lower_s.iloc[-2]), float(lower_s.iloc[-1])
        mid_now = float(mid_s.iloc[-1])

        if pd.isna(u_prev) or pd.isna(l_prev) or pd.isna(mid_now):
            return None

        direction: Optional[str] = None
        if c_prev < l_prev and rsi_prev < self.cfg.rsi_oversold and c_now > l_now and c_now < mid_now:
            direction = "BUY"
            extreme = min(float(df_15m["low"].iloc[-2]), float(df_15m["low"].iloc[-1]), l_prev, l_now)
            raw_sl = extreme - self.cfg.sl_atr_buffer * atr_val
            entry, sl = apply_spread("BUY", c_now, raw_sl, self.inst.spread_pips, self.inst.pip_size)
            tp1 = mid_now
            tp2 = u_now
            swing_ref = extreme
            reason = f"ADX={adx_val:.1f}<20; prev close<lower BB & RSI={rsi_prev:.1f}<{self.cfg.rsi_oversold:.0f}, closed back inside"
        elif c_prev > u_prev and rsi_prev > self.cfg.rsi_overbought and c_now < u_now and c_now > mid_now:
            direction = "SELL"
            extreme = max(float(df_15m["high"].iloc[-2]), float(df_15m["high"].iloc[-1]), u_prev, u_now)
            raw_sl = extreme + self.cfg.sl_atr_buffer * atr_val
            entry, sl = apply_spread("SELL", c_now, raw_sl, self.inst.spread_pips, self.inst.pip_size)
            tp1 = mid_now
            tp2 = l_now
            swing_ref = extreme
            reason = f"ADX={adx_val:.1f}<20; prev close>upper BB & RSI={rsi_prev:.1f}>{self.cfg.rsi_overbought:.0f}, closed back inside"
        else:
            return None

        rr1 = calculate_rr(entry, sl, tp1)
        rr2 = calculate_rr(entry, sl, tp2)
        if max(rr1, rr2) + 1e-6 < min_rr:
            return None

        return build_candidate(
            strategy=self.name,
            direction=direction,  # type: ignore[arg-type]
            entry=entry,
            sl=sl,
            tp1=tp1,
            tp2=tp2,
            timeframe=self.cfg.timeframe,
            setup_bar_ts=bar_ts,
            setup_swing_price=swing_ref,
            reason=reason,
            allow_counter_trend=self.cfg.allow_counter_trend,
            metadata={
                "adx": round(adx_val, 2),
                "rsi_prev": round(rsi_prev, 2),
                "bb_mid": round_price(mid_now),
                "bb_upper": round_price(u_now),
                "bb_lower": round_price(l_now),
            },
            pip_size=self.inst.pip_size,
        )
