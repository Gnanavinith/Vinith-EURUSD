"""
Optional Harmonic Patterns Module (OFF by default: enabled=false).
Detects Gartley, Bat, Butterfly, Crab, and Cypher XABCD patterns over confirmed 15m swing pivots.
"""
from __future__ import annotations

from typing import Dict, Optional, Tuple
import pandas as pd

from app.config import HarmonicsConfig, InstrumentConfig
from app.indicators.core import apply_spread, atr, round_price
from app.strategies.base import StrategyCandidate, build_candidate


_PATTERN_RULES: Dict[str, Tuple[Tuple[float, float], Tuple[float, float], Tuple[float, float]]] = {
    # pattern: ((AB/XA min, max), (BC/AB min, max), (CD/XA min, max))
    "Gartley": ((0.55, 0.68), (0.382, 0.886), (0.74, 0.83)),
    "Bat": ((0.382, 0.55), (0.382, 0.886), (0.84, 0.92)),
    "Butterfly": ((0.74, 0.83), (0.382, 0.886), (1.22, 1.32)),
    "Crab": ((0.382, 0.618), (0.382, 0.886), (1.55, 1.68)),
    "Cypher": ((0.382, 0.618), (1.13, 1.414), (0.74, 0.83)),
}


class HarmonicsStrategy:
    name = "Harmonic Pattern"

    def __init__(
        self,
        cfg: Optional[HarmonicsConfig] = None,
        inst: Optional[InstrumentConfig] = None,
    ):
        self.cfg = cfg or HarmonicsConfig()
        self.inst = inst or InstrumentConfig()

    def evaluate(self, df_15m: pd.DataFrame, min_rr: float = 1.5) -> Optional[StrategyCandidate]:
        if not self.cfg.enabled or df_15m is None or len(df_15m) < 40:
            return None

        # Extract alternating confirmed pivots
        from app.strategies.smc import detect_swings

        highs, lows = detect_swings(df_15m, left=self.cfg.swing_length, right=self.cfg.swing_length)
        pivots = sorted(highs + lows, key=lambda p: p.index)
        if len(pivots) < 5:
            return None

        # Ensure alternating high/low
        alt = [pivots[0]]
        for p in pivots[1:]:
            if p.kind == alt[-1].kind:
                if (p.kind == "high" and p.price > alt[-1].price) or (p.kind == "low" and p.price < alt[-1].price):
                    alt[-1] = p
            else:
                alt.append(p)

        if len(alt) < 5:
            return None

        x, a, b, c, d = alt[-5:]
        xa = abs(a.price - x.price)
        ab = abs(b.price - a.price)
        bc = abs(c.price - b.price)
        xd = abs(d.price - x.price)
        if xa <= 1e-6 or ab <= 1e-6 or bc <= 1e-6:
            return None

        r_ab = ab / xa
        r_bc = bc / ab
        r_xd = xd / xa
        tol = float(self.cfg.ratio_tolerance)

        matched: Optional[str] = None
        for pname in self.cfg.patterns:
            rule = _PATTERN_RULES.get(pname)
            if not rule:
                continue
            (ab_lo, ab_hi), (bc_lo, bc_hi), (xd_lo, xd_hi) = rule
            if (
                (ab_lo - tol) <= r_ab <= (ab_hi + tol)
                and (bc_lo - tol) <= r_bc <= (bc_hi + tol)
                and (xd_lo - tol) <= r_xd <= (xd_hi + tol)
            ):
                matched = pname
                break

        if matched is None:
            return None

        atr_val = float(atr(df_15m, 14).iloc[-1])
        c_now = float(df_15m["close"].iloc[-1])
        bar_ts = int(df_15m["time"].iloc[-1]) if "time" in df_15m.columns else 0

        if d.kind == "low" and c_now > d.price:
            raw_sl = min(d.price, x.price) - 0.25 * atr_val
            entry, sl = apply_spread("BUY", c_now, raw_sl, self.inst.spread_pips, self.inst.pip_size)
            risk_dist = entry - sl
            tp1 = max(entry + min_rr * risk_dist, d.price + 0.382 * abs(a.price - d.price))
            tp2 = max(tp1, d.price + 0.618 * abs(a.price - d.price))
            return build_candidate(
                strategy=self.name,
                direction="BUY",
                entry=entry,
                sl=sl,
                tp1=tp1,
                tp2=tp2,
                timeframe=self.cfg.timeframe,
                setup_bar_ts=bar_ts,
                setup_swing_price=d.price,
                reason=f"Bullish {matched} harmonic D-point completion at {d.price:.5f}",
                metadata={"pattern": matched, "r_ab": round(r_ab, 3), "r_xd": round(r_xd, 3)},
                pip_size=self.inst.pip_size,
            )

        if d.kind == "high" and c_now < d.price:
            raw_sl = max(d.price, x.price) + 0.25 * atr_val
            entry, sl = apply_spread("SELL", c_now, raw_sl, self.inst.spread_pips, self.inst.pip_size)
            risk_dist = sl - entry
            tp1 = min(entry - min_rr * risk_dist, d.price - 0.382 * abs(d.price - a.price))
            tp2 = min(tp1, d.price - 0.618 * abs(d.price - a.price))
            return build_candidate(
                strategy=self.name,
                direction="SELL",
                entry=entry,
                sl=sl,
                tp1=tp1,
                tp2=tp2,
                timeframe=self.cfg.timeframe,
                setup_bar_ts=bar_ts,
                setup_swing_price=d.price,
                reason=f"Bearish {matched} harmonic D-point completion at {d.price:.5f}",
                metadata={"pattern": matched, "r_ab": round(r_ab, 3), "r_xd": round(r_xd, 3)},
                pip_size=self.inst.pip_size,
            )
        return None
