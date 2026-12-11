"""
Strategy 5: MACD + EMA Trend Confirmation (1h).
- MACD = EMA12 - EMA26; signal = EMA9(MACD); histogram = MACD - signal.
- Buy: MACD crosses above signal while above zero, price above EMA50.
- Sell: mirror (MACD crosses below signal while below zero, price below EMA50).
- SL = 1.5 * ATR(14) (+ spread). TP = 2R (TP1=2R, TP2=3R or 1.5R/2.0R -> set TP1=2.0R, TP2=2.5R).
"""
from __future__ import annotations

from typing import Optional
import pandas as pd

from app.config import InstrumentConfig, MacdEmaConfig
from app.indicators.core import apply_spread, atr, crossover, crossunder, ema, macd, round_price
from app.strategies.base import StrategyCandidate, build_candidate


class MacdEmaStrategy:
    name = "MACD + EMA Trend"

    def __init__(
        self,
        cfg: Optional[MacdEmaConfig] = None,
        inst: Optional[InstrumentConfig] = None,
    ):
        self.cfg = cfg or MacdEmaConfig()
        self.inst = inst or InstrumentConfig()

    def evaluate(
        self,
        df_1h: Optional[pd.DataFrame],
        min_rr: float = 1.5,
    ) -> Optional[StrategyCandidate]:
        if not self.cfg.enabled or df_1h is None or len(df_1h) < 55:
            return None

        close = df_1h["close"].astype(float)
        macd_line, sig_line, hist = macd(
            close,
            fast_period=self.cfg.fast_period,
            slow_period=self.cfg.slow_period,
            signal_period=self.cfg.signal_period,
        )
        ema50 = ema(close, self.cfg.ema_trend_period)
        atr_val = float(atr(df_1h, 14).iloc[-1])
        if atr_val <= 0:
            return None

        c_now = float(close.iloc[-1])
        e50_now = float(ema50.iloc[-1])
        m_now = float(macd_line.iloc[-1])
        s_now = float(sig_line.iloc[-1])
        h_now = float(hist.iloc[-1])

        if crossover(macd_line, sig_line) and m_now > 0.0 and c_now > e50_now:
            direction = "BUY"
            raw_sl = c_now - self.cfg.sl_atr_mult * atr_val
            entry, sl = apply_spread("BUY", c_now, raw_sl, self.inst.spread_pips, self.inst.pip_size)
            risk_dist = entry - sl
            tp1 = entry + max(min_rr, self.cfg.tp_rr) * risk_dist
            tp2 = entry + (max(min_rr, self.cfg.tp_rr) + 1.0) * risk_dist
            swing_ref = float(df_1h["low"].iloc[-5:].min())
            reason = f"1h MACD bullish cross above 0 ({m_now:.5f}) & close > EMA50 ({e50_now:.5f})"
            bias = "BULLISH"
        elif crossunder(macd_line, sig_line) and m_now < 0.0 and c_now < e50_now:
            direction = "SELL"
            raw_sl = c_now + self.cfg.sl_atr_mult * atr_val
            entry, sl = apply_spread("SELL", c_now, raw_sl, self.inst.spread_pips, self.inst.pip_size)
            risk_dist = sl - entry
            tp1 = entry - max(min_rr, self.cfg.tp_rr) * risk_dist
            tp2 = entry - (max(min_rr, self.cfg.tp_rr) + 1.0) * risk_dist
            swing_ref = float(df_1h["high"].iloc[-5:].max())
            reason = f"1h MACD bearish cross below 0 ({m_now:.5f}) & close < EMA50 ({e50_now:.5f})"
            bias = "BEARISH"
        else:
            return None

        bar_ts = int(df_1h["time"].iloc[-1]) if "time" in df_1h.columns else 0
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
            htf_bias=bias,
            metadata={
                "macd": round(m_now, 6),
                "signal": round(s_now, 6),
                "histogram": round(h_now, 6),
                "ema50": round_price(e50_now),
            },
            pip_size=self.inst.pip_size,
        )
