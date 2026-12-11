"""
Shared strategy models, session/news helpers, and base classes for EUR/USD strategies.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
import numbers
from typing import Any, Dict, List, Literal, Optional, Tuple
from zoneinfo import ZoneInfo

import pandas as pd

from app.config import StrategyConfig, config as app_config
from app.indicators.core import PIP_SIZE, calculate_rr, pips_between, round_price
from app.regime import MarketRegime

LONDON_TZ = ZoneInfo("Europe/London")
Direction = Literal["BUY", "SELL"]


@dataclass
class StrategyCandidate:
    """Standardized candidate produced by an individual EUR/USD strategy module."""

    strategy: str
    direction: Direction
    entry: float
    sl: float
    tp1: float
    tp2: float
    sl_pips: float
    tp1_pips: float
    tp2_pips: float
    rr: float
    timeframe: str
    setup_bar_ts: int
    setup_swing_price: float
    reason: str
    session: str = "UTC"
    htf_bias: str = "NEUTRAL"
    allow_counter_trend: bool = False
    entry_touched: bool = True
    entry_zone: Optional[List[float]] = None
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def to_utc_datetime(ts: Any) -> Optional[datetime]:
    """Convert Unix seconds/ms or datetime-like value to timezone-aware UTC datetime."""
    if ts is None or (isinstance(ts, numbers.Real) and pd.isna(ts)):
        return None
    try:
        if isinstance(ts, numbers.Real) and not isinstance(ts, bool):
            val = float(ts)
            if val > 1e12:
                val /= 1000.0
            return datetime.fromtimestamp(val, tz=timezone.utc)
        dt = pd.to_datetime(ts, utc=True)
        return dt.to_pydatetime()
    except Exception:
        return None


def _hhmm_to_minutes(hhmm: str, default_min: int) -> int:
    try:
        parts = hhmm.strip().split(":")
        return int(parts[0]) * 60 + int(parts[1])
    except Exception:
        return default_min


def get_trading_session(ts: Any, s_cfg: Optional[StrategyConfig] = None) -> Tuple[bool, str, int]:
    """
    Check if a UTC timestamp is inside London (07:00-16:00 UTC) or New York (12:00-21:00 UTC).
    Returns (in_session, session_label, session_weight).
    London-NY overlap (12:00-16:00 UTC) receives strongest weight (2).
    """
    dt = to_utc_datetime(ts)
    if dt is None:
        return True, "NO_TIMESTAMP", 1

    cfg = s_cfg or app_config.strategy
    ldn_s = _hhmm_to_minutes(cfg.london_start_utc, 7 * 60)
    ldn_e = _hhmm_to_minutes(cfg.london_end_utc, 16 * 60)
    ny_s = _hhmm_to_minutes(cfg.ny_start_utc, 12 * 60)
    ny_e = _hhmm_to_minutes(cfg.ny_end_utc, 21 * 60)
    ov_s = _hhmm_to_minutes(cfg.overlap_start_utc, 12 * 60)
    ov_e = _hhmm_to_minutes(cfg.overlap_end_utc, 16 * 60)

    mins = dt.hour * 60 + dt.minute
    in_ldn = ldn_s <= mins < ldn_e
    in_ny = ny_s <= mins < ny_e
    in_overlap = ov_s <= mins < ov_e

    if in_overlap or (in_ldn and in_ny):
        return True, "LONDON_NY_OVERLAP", 2
    if in_ldn:
        return True, "LONDON", 1
    if in_ny:
        return True, "NEW_YORK", 1
    return False, f"OFF_SESSION({dt.strftime('%H:%M')} UTC)", 0


def is_news_blackout(
    ts: Any,
    events: Optional[List[Dict[str, str]]] = None,
    blackout_minutes: int = 30,
) -> Tuple[bool, str]:
    """
    Return (True, label) if timestamp falls within +/- blackout_minutes (default 30)
    of a configured high-impact news event (NFP, CPI, FOMC, ECB) or first-Friday NFP window.
    """
    dt = to_utc_datetime(ts)
    if dt is None:
        return False, "OK"

    for ev in events or []:
        date_s = str(ev.get("date") or "").strip()
        time_s = str(ev.get("time") or "").strip()
        label = str(ev.get("label") or "NEWS").strip()
        if not date_s or not time_s:
            continue
        try:
            ev_dt = datetime.strptime(f"{date_s} {time_s}", "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)
            diff_min = abs((dt - ev_dt).total_seconds()) / 60.0
            if diff_min <= float(blackout_minutes):
                return True, f"{label} ({date_s} {time_s} UTC)"
        except Exception:
            continue

    # Automatic fallback for US NFP (first Friday of month around 13:30 UTC / 12:30 DST)
    if dt.weekday() == 4 and 1 <= dt.day <= 7:
        mins = dt.hour * 60 + dt.minute
        if (12 * 60) <= mins <= (14 * 60):
            return True, "NFP_FIRST_FRIDAY"

    return False, "OK"


def build_candidate(
    strategy: str,
    direction: Direction,
    entry: float,
    sl: float,
    tp1: float,
    tp2: float,
    timeframe: str,
    setup_bar_ts: int,
    setup_swing_price: float,
    reason: str,
    session: str = "UTC",
    htf_bias: str = "NEUTRAL",
    allow_counter_trend: bool = False,
    entry_touched: bool = True,
    entry_zone: Optional[List[float]] = None,
    metadata: Optional[Dict[str, Any]] = None,
    pip_size: float = PIP_SIZE,
) -> Optional[StrategyCandidate]:
    """Construct a validated, 5-decimal rounded StrategyCandidate."""
    e = round_price(entry)
    s = round_price(sl)
    t1 = round_price(tp1)
    t2 = round_price(tp2)
    is_buy = direction == "BUY"
    if is_buy and not (s < e < t1):
        return None
    if not is_buy and not (t1 < e < s):
        return None
    if is_buy and t2 < t1:
        t2 = t1
    if not is_buy and t2 > t1:
        t2 = t1

    sl_pips = round(abs(pips_between(e, s, pip_size)), 1)
    tp1_pips = round(abs(pips_between(e, t1, pip_size)), 1)
    tp2_pips = round(abs(pips_between(e, t2, pip_size)), 1)
    if sl_pips <= 0:
        return None

    rr1 = calculate_rr(e, s, t1)
    rr2 = calculate_rr(e, s, t2)
    effective_rr = round(max(rr1, rr2) if tp2_pips > tp1_pips else rr1, 2)

    return StrategyCandidate(
        strategy=strategy,
        direction=direction,
        entry=e,
        sl=s,
        tp1=t1,
        tp2=t2,
        sl_pips=sl_pips,
        tp1_pips=tp1_pips,
        tp2_pips=tp2_pips,
        rr=round(rr1, 2),
        timeframe=timeframe,
        setup_bar_ts=int(setup_bar_ts),
        setup_swing_price=round_price(setup_swing_price),
        reason=reason,
        session=session,
        htf_bias=htf_bias,
        allow_counter_trend=allow_counter_trend,
        entry_touched=entry_touched,
        entry_zone=[round_price(z) for z in entry_zone] if entry_zone else None,
        metadata={**(metadata or {}), "rr_tp1": round(rr1, 2), "rr_tp2": round(rr2, 2), "effective_rr": effective_rr},
    )


class BaseStrategy(ABC):
    def __init__(self, name: str, allowed_regimes: list[MarketRegime]):
        self.name = name
        self.allowed_regimes = allowed_regimes

    @abstractmethod
    def vote(self, df_15m: pd.DataFrame, df_1h: Optional[pd.DataFrame] = None) -> float:
        """Return score in [-1.0, +1.0]."""
        pass
