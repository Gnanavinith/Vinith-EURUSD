"""
Strategy 4: Daily Pivot Points + 50-Pip Round Numbers (15m, London/NY).
- Pivot P=(H+L+C)/3 using previous day's H, L, C; R1..R3 and S1..S3.
- Round-number levels every 50 pips (x.xx00 and x.xx50).
- Signal:
  1) Wick rejection (>50% of body) at a pivot or round level, closing away from level, OR
  2) Break and retest of a pivot or round level, OR
  3) London-open style: after the first 15m candle of London open (08:15 Europe/London),
     buy if price holds above P (target R1/R2), sell if below P (target S1/S2).
"""
from __future__ import annotations

from typing import Optional, Tuple
from zoneinfo import ZoneInfo

import pandas as pd

from app.config import InstrumentConfig, PivotRoundConfig
from app.indicators.core import apply_spread, calculate_rr, pips_to_price, round_price
from app.indicators.pivots import all_key_levels, compute_daily_pivots, get_previous_day_hlc
from app.strategies.base import StrategyCandidate, build_candidate, get_trading_session, to_utc_datetime


class PivotRoundStrategy:
    name = "Pivot + Round Number"

    def __init__(
        self,
        cfg: Optional[PivotRoundConfig] = None,
        inst: Optional[InstrumentConfig] = None,
    ):
        self.cfg = cfg or PivotRoundConfig()
        self.inst = inst or InstrumentConfig()
        self.london_tz = ZoneInfo("Europe/London")

    def _next_targets(
        self,
        direction: str,
        entry: float,
        sl: float,
        levels: list[Tuple[str, float]],
        min_rr: float,
    ) -> Tuple[float, float]:
        risk_dist = abs(entry - sl)
        if direction == "BUY":
            above = sorted({lvl for _, lvl in levels if lvl > entry + risk_dist * 0.8})
            tp1 = above[0] if above else entry + min_rr * risk_dist
            tp2 = above[1] if len(above) > 1 else max(tp1 + risk_dist * 0.5, entry + 2.0 * risk_dist)
            if calculate_rr(entry, sl, tp1) < min_rr and len(above) > 1:
                tp1 = above[1]
                tp2 = above[2] if len(above) > 2 else tp1 + risk_dist
            if calculate_rr(entry, sl, tp2) < min_rr:
                tp2 = entry + max(min_rr, 2.0) * risk_dist
                if calculate_rr(entry, sl, tp1) < min_rr:
                    tp1 = entry + min_rr * risk_dist
            return tp1, tp2
        else:
            below = sorted({lvl for _, lvl in levels if lvl < entry - risk_dist * 0.8}, reverse=True)
            tp1 = below[0] if below else entry - min_rr * risk_dist
            tp2 = below[1] if len(below) > 1 else min(tp1 - risk_dist * 0.5, entry - 2.0 * risk_dist)
            if calculate_rr(entry, sl, tp1) < min_rr and len(below) > 1:
                tp1 = below[1]
                tp2 = below[2] if len(below) > 2 else tp1 - risk_dist
            if calculate_rr(entry, sl, tp2) < min_rr:
                tp2 = entry - max(min_rr, 2.0) * risk_dist
                if calculate_rr(entry, sl, tp1) < min_rr:
                    tp1 = entry - min_rr * risk_dist
            return tp1, tp2

    def evaluate(
        self,
        df_15m: pd.DataFrame,
        df_1d: Optional[pd.DataFrame] = None,
        min_rr: float = 1.5,
    ) -> Optional[StrategyCandidate]:
        if not self.cfg.enabled or df_15m is None or len(df_15m) < 10:
            return None

        last_row = df_15m.iloc[-1]
        prev_row = df_15m.iloc[-2]
        bar_ts = int(last_row["time"]) if "time" in df_15m.columns else 0
        in_sess, sess_name, _ = get_trading_session(bar_ts)
        if not in_sess:
            return None

        hlc = get_previous_day_hlc(df_15m=df_15m, df_1d=df_1d, current_ts=bar_ts if bar_ts > 0 else None)
        if hlc is None:
            return None

        pivots = compute_daily_pivots(*hlc)
        c_now = float(last_row["close"])
        o_now = float(last_row["open"])
        h_now = float(last_row["high"])
        l_now = float(last_row["low"])
        c_prev = float(prev_row["close"])
        o_prev = float(prev_row["open"])

        levels = all_key_levels(c_now, pivots=pivots, round_step_pips=self.cfg.round_step_pips)
        tol = pips_to_price(self.cfg.touch_tolerance_pips, self.inst.pip_size)
        sl_buf = pips_to_price(self.cfg.sl_pips_buffer, self.inst.pip_size)

        body = max(abs(c_now - o_now), self.inst.pip_size * 0.5)
        lower_wick = min(o_now, c_now) - l_now
        upper_wick = h_now - max(o_now, c_now)

        direction: Optional[str] = None
        raw_sl = 0.0
        swing_ref = 0.0
        reason = ""
        matched_lvl_name = ""

        # 1. Wick Rejection at Pivot or Round Level
        for name, lvl in levels:
            if abs(l_now - lvl) <= tol and c_now > lvl and c_now > o_now and lower_wick > self.cfg.min_wick_body_ratio * body:
                direction = "BUY"
                raw_sl = min(l_now, lvl) - sl_buf
                swing_ref = l_now
                matched_lvl_name = name
                reason = f"Bullish wick rejection at {name} ({lvl:.5f})"
                break
            if abs(h_now - lvl) <= tol and c_now < lvl and c_now < o_now and upper_wick > self.cfg.min_wick_body_ratio * body:
                direction = "SELL"
                raw_sl = max(h_now, lvl) + sl_buf
                swing_ref = h_now
                matched_lvl_name = name
                reason = f"Bearish wick rejection at {name} ({lvl:.5f})"
                break

        # 2. Break & Retest
        if direction is None and self.cfg.break_retest_mode:
            for name, lvl in levels:
                if o_prev < lvl < c_prev and l_now <= lvl + tol and c_now > lvl and c_now > o_now:
                    direction = "BUY"
                    raw_sl = min(l_now, lvl) - sl_buf
                    swing_ref = l_now
                    matched_lvl_name = name
                    reason = f"Break and retest above {name} ({lvl:.5f})"
                    break
                if o_prev > lvl > c_prev and h_now >= lvl - tol and c_now < lvl and c_now < o_now:
                    direction = "SELL"
                    raw_sl = max(h_now, lvl) + sl_buf
                    swing_ref = h_now
                    matched_lvl_name = name
                    reason = f"Break and retest below {name} ({lvl:.5f})"
                    break

        # 3. London-open style: 2nd 15m bar (08:15 London) holds above/below daily Pivot P
        if direction is None and self.cfg.london_open_mode and bar_ts > 0:
            dt_utc = to_utc_datetime(bar_ts)
            if dt_utc is not None:
                dt_ldn = dt_utc.astimezone(self.london_tz)
                if dt_ldn.hour == 8 and dt_ldn.minute == 15:
                    if c_prev > pivots.p and c_now > pivots.p and l_now > pivots.s1:
                        direction = "BUY"
                        raw_sl = min(l_now, float(prev_row["low"]), pivots.p) - sl_buf
                        swing_ref = raw_sl
                        matched_lvl_name = "P"
                        reason = f"London open holding above daily Pivot P ({pivots.p:.5f})"
                    elif c_prev < pivots.p and c_now < pivots.p and h_now < pivots.r1:
                        direction = "SELL"
                        raw_sl = max(h_now, float(prev_row["high"]), pivots.p) + sl_buf
                        swing_ref = raw_sl
                        matched_lvl_name = "P"
                        reason = f"London open holding below daily Pivot P ({pivots.p:.5f})"

        if direction is None:
            return None

        entry, sl = apply_spread(direction, c_now, raw_sl, self.inst.spread_pips, self.inst.pip_size)
        tp1, tp2 = self._next_targets(direction, entry, sl, levels, min_rr=min_rr)
        if max(calculate_rr(entry, sl, tp1), calculate_rr(entry, sl, tp2)) + 1e-6 < min_rr:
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
            session=sess_name,
            metadata={"level": matched_lvl_name, "pivots": pivots.as_dict()},
            pip_size=self.inst.pip_size,
        )
