"""
Strategy 1: London Range Breakout (main, 15m).
- Asian range: 00:00-07:00 UTC (or pre-open box: 05:00-08:00 Europe/London).
- Trade window: 08:00-11:00 Europe/London (DST-aware via zoneinfo).
- Range filter: 12 to 45 pips.
- Entry: 15m candle closes outside range + buffer (2 pips), or breakout-and-retest variant.
- SL: opposite side of range (or mid-range, config) + spread.
- TP1 = 1.0 x range, TP2 = 1.5-2.0 x range, min R:R 1.5.
- One breakout trade per day.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional, Set
from zoneinfo import ZoneInfo

import pandas as pd

from app.config import InstrumentConfig, LondonBreakoutConfig, RiskConfig
from app.indicators.core import PIP_SIZE, apply_spread, calculate_rr, pips_between, pips_to_price, round_price
from app.strategies.base import StrategyCandidate, build_candidate, to_utc_datetime


def _hhmm_min(hhmm: str, default: int) -> int:
    try:
        h, m = hhmm.strip().split(":")
        return int(h) * 60 + int(m)
    except Exception:
        return default


class LondonBreakoutStrategy:
    name = "London Breakout"

    def __init__(
        self,
        cfg: Optional[LondonBreakoutConfig] = None,
        inst: Optional[InstrumentConfig] = None,
        risk_cfg: Optional[RiskConfig] = None,
    ):
        self.cfg = cfg or LondonBreakoutConfig()
        self.inst = inst or InstrumentConfig()
        self.risk_cfg = risk_cfg or RiskConfig()
        self.tz = ZoneInfo(self.cfg.timezone)
        self._traded_dates: Set[str] = set()

    def reset_daily_state(self) -> None:
        self._traded_dates.clear()

    def evaluate(
        self,
        df_15m: pd.DataFrame,
        already_traded_today: bool = False,
        min_rr: float = 1.5,
    ) -> Optional[StrategyCandidate]:
        if not self.cfg.enabled or df_15m is None or len(df_15m) < 10 or "time" not in df_15m.columns:
            return None

        last_row = df_15m.iloc[-1]
        last_ts = int(last_row["time"])
        dt_utc = to_utc_datetime(last_ts)
        if dt_utc is None:
            return None

        dt_ldn = dt_utc.astimezone(self.tz)
        ldn_date = dt_ldn.strftime("%Y-%m-%d")
        if already_traded_today or (self.cfg.max_trades_per_day <= 1 and ldn_date in self._traded_dates):
            return None

        trade_start = _hhmm_min(self.cfg.trade_start_london, 8 * 60)
        trade_end = _hhmm_min(self.cfg.trade_end_london, 11 * 60)
        ldn_mins = dt_ldn.hour * 60 + dt_ldn.minute
        if not (trade_start <= ldn_mins < trade_end):
            return None

        # Gather box candles for today's date
        box_bars = []
        trade_window_bars = []
        asian_s = _hhmm_min(self.cfg.asian_start_utc, 0)
        asian_e = _hhmm_min(self.cfg.asian_end_utc, 7 * 60)
        pre_s = _hhmm_min(self.cfg.pre_open_start_london, 5 * 60)
        pre_e = _hhmm_min(self.cfg.pre_open_end_london, 8 * 60)

        for idx in range(len(df_15m)):
            row = df_15m.iloc[idx]
            r_dt_utc = to_utc_datetime(int(row["time"]))
            if r_dt_utc is None:
                continue
            r_dt_ldn = r_dt_utc.astimezone(self.tz)
            if self.cfg.box_mode == "pre_open":
                if r_dt_ldn.strftime("%Y-%m-%d") == ldn_date:
                    rm = r_dt_ldn.hour * 60 + r_dt_ldn.minute
                    if pre_s <= rm < pre_e:
                        box_bars.append(row)
            else:
                if r_dt_utc.strftime("%Y-%m-%d") == dt_utc.strftime("%Y-%m-%d"):
                    um = r_dt_utc.hour * 60 + r_dt_utc.minute
                    if asian_s <= um < asian_e:
                        box_bars.append(row)

            if r_dt_ldn.strftime("%Y-%m-%d") == ldn_date:
                rm = r_dt_ldn.hour * 60 + r_dt_ldn.minute
                if trade_start <= rm <= ldn_mins:
                    trade_window_bars.append(row)

        if len(box_bars) < 4:
            return None

        range_high = max(float(b["high"]) for b in box_bars)
        range_low = min(float(b["low"]) for b in box_bars)
        range_price = range_high - range_low
        range_pips = pips_between(range_low, range_high, self.inst.pip_size)

        if range_pips < self.cfg.min_range_pips or range_pips > self.cfg.max_range_pips:
            return None

        buf = pips_to_price(self.cfg.breakout_buffer_pips, self.inst.pip_size)
        upper_trig = range_high + buf
        lower_trig = range_low - buf
        close_now = float(last_row["close"])
        low_now = float(last_row["low"])
        high_now = float(last_row["high"])

        direction: Optional[str] = None
        if self.cfg.retest_mode:
            # Need prior bar in trade window to have broken out, and current bar to retest & close in breakout dir
            prior_bars = trade_window_bars[:-1]
            broke_up = any(float(b["close"]) > upper_trig for b in prior_bars)
            broke_dn = any(float(b["close"]) < lower_trig for b in prior_bars)
            if broke_up and low_now <= upper_trig and close_now > range_high:
                direction = "BUY"
            elif broke_dn and high_now >= lower_trig and close_now < range_low:
                direction = "SELL"
        else:
            if close_now > upper_trig:
                direction = "BUY"
            elif close_now < lower_trig:
                direction = "SELL"

        if direction is None:
            return None

        mid_range = (range_high + range_low) / 2.0
        if direction == "BUY":
            raw_sl = mid_range if self.cfg.sl_mode == "mid" else range_low
            entry, sl = apply_spread("BUY", close_now, raw_sl, self.inst.spread_pips, self.inst.pip_size)
            tp1 = entry + self.cfg.tp1_range_mult * range_price
            tp2 = entry + self.cfg.tp2_range_mult * range_price
            swing_ref = range_low
            box_label = "pre-open box" if self.cfg.box_mode == "pre_open" else "Asian range"
            reason = f"closed above {box_label} high {range_high:.5f} (range {range_pips:.1f} pips)"
        else:
            raw_sl = mid_range if self.cfg.sl_mode == "mid" else range_high
            entry, sl = apply_spread("SELL", close_now, raw_sl, self.inst.spread_pips, self.inst.pip_size)
            tp1 = entry - self.cfg.tp1_range_mult * range_price
            tp2 = entry - self.cfg.tp2_range_mult * range_price
            swing_ref = range_high
            box_label = "pre-open box" if self.cfg.box_mode == "pre_open" else "Asian range"
            reason = f"closed below {box_label} low {range_low:.5f} (range {range_pips:.1f} pips)"

        # Verify minimum R:R (check TP2 when SL=opposite so 1.5-2.0x range satisfies min_rr >= 1.5)
        rr1 = calculate_rr(entry, sl, tp1)
        rr2 = calculate_rr(entry, sl, tp2)
        if max(rr1, rr2) + 1e-6 < min_rr:
            return None

        cand = build_candidate(
            strategy=self.name,
            direction=direction,  # type: ignore[arg-type]
            entry=entry,
            sl=sl,
            tp1=tp1,
            tp2=tp2,
            timeframe=self.cfg.timeframe,
            setup_bar_ts=last_ts,
            setup_swing_price=swing_ref,
            reason=reason,
            session="LONDON",
            metadata={
                "range_high": round_price(range_high),
                "range_low": round_price(range_low),
                "range_pips": round(range_pips, 1),
                "box_mode": self.cfg.box_mode,
                "retest_mode": self.cfg.retest_mode,
                "london_date": ldn_date,
            },
            pip_size=self.inst.pip_size,
        )
        if cand is not None:
            self._traded_dates.add(ldn_date)
        return cand
