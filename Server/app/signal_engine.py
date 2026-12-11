"""
EUR/USD Signal-Only Engine (Phase 1):
- Evaluates 6 EUR/USD strategies (+ optional harmonics) on CLOSED candles only.
- Applies Global Rules (HTF 4h/1h bias, London/NY sessions, news blackout, min R:R 1.5,
  max 2 signals/day, max 1 active, stop after 2 consecutive SL, dedupe, 8-bar expiry).
- Scores confluence (0-100) and computes lot sizing (1% at 80+, 0.5% at 60-79).
- Monitors active signal lifecycle on closed candles and 2-min /price polls.
- Never places, modifies, or cancels orders (EXECUTION_ENABLED=false hard-enforced).
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import time
from typing import Any, Dict, List, Optional, Tuple
import pandas as pd

from app.config import AppConfig, config as default_config
from app.indicators.core import (
    PIP_SIZE,
    atr,
    adx,
    calculate_lots,
    ema,
    pips_between,
    pips_to_price,
    round_price,
)
from app.indicators.fibonacci import find_latest_swing_fib
from app.indicators.pivots import all_key_levels, compute_daily_pivots, get_previous_day_hlc
from app.regime import MarketRegime, detect_regime
from app.signal_logger import SignalLogger
from app.stats.bucket_stats import BucketStatsTracker
from app.strategies.base import StrategyCandidate, get_trading_session, is_news_blackout
from app.strategies.ema_pullback import EmaPullbackStrategy
from app.strategies.harmonics import HarmonicsStrategy
from app.strategies.london_breakout import LondonBreakoutStrategy
from app.strategies.macd_ema import MacdEmaStrategy
from app.strategies.pivot_round import PivotRoundStrategy
from app.strategies.rsi_bb_reversion import RsiBbReversionStrategy
from app.strategies.smc import (
    SmcStrategy,
    _resample_1h_to_4h,
    detect_swings,
    determine_htf_bias,
    find_liquidity_pools,
)
from app.telegram import TelegramNotifier, telegram_notifier
from app.twelvedata_client import TwelveDataClient, is_forex_market_open

log = logging.getLogger("signal_engine")


def compute_leg_outcome(
    direction: str,
    entry_price: float,
    stop_loss: float,
    exit_price: float,
    fraction: float = 1.0,
    slippage_pips: float = 0.0,
    pip_size: float = PIP_SIZE,
) -> Tuple[float, float]:
    """Compute (net_r, net_pips) for a position leg."""
    if fraction <= 0.0:
        return 0.0, 0.0
    is_buy = direction.upper() in ("BUY", "LONG")
    risk_dist = (entry_price - stop_loss) if is_buy else (stop_loss - entry_price)
    if risk_dist <= 0:
        return 0.0, 0.0
    slip = max(0.0, float(slippage_pips)) * pip_size
    raw_pnl = (exit_price - entry_price) if is_buy else (entry_price - exit_price)
    net_pnl = raw_pnl - slip
    r_val = (net_pnl / risk_dist) * fraction
    pips_val = (net_pnl / pip_size) * fraction
    return r_val, pips_val


def compute_partial_outcome(
    direction: str,
    entry_price: float,
    stop_loss: float,
    tp1_price: float,
    second_exit_price: float,
    tp1_fraction: float = 0.5,
    slippage_pips: float = 0.0,
    pip_size: float = PIP_SIZE,
) -> Tuple[float, float]:
    f1 = max(0.0, min(1.0, float(tp1_fraction)))
    f2 = 1.0 - f1
    r1, p1 = compute_leg_outcome(direction, entry_price, stop_loss, tp1_price, f1, slippage_pips, pip_size)
    r2, p2 = compute_leg_outcome(direction, entry_price, stop_loss, second_exit_price, f2, slippage_pips, pip_size)
    return round(r1 + r2, 4), round(p1 + p2, 1)


def compute_confluence_score(
    candidate: StrategyCandidate,
    htf_bias: str,
    df_15m: pd.DataFrame,
    df_1d: Optional[pd.DataFrame],
    recent_candidates: List[Dict[str, Any]],
    pip_size: float = PIP_SIZE,
    key_level_tol_pips: float = 10.0,
    agreement_window_secs: int = 5 * 900,
) -> Tuple[int, Dict[str, Any]]:
    """
    Confluence score 0-100:
      +40 valid setup
      +20 trend agreement (1h/4h agrees with BUY/SELL)
      +20 key level confluence (pivot, round number, Fibonacci 38.2-78.6%, or 15m liquidity pool)
      +20 second strategy agrees in the same direction within 5 candles
    """
    score = 40
    breakdown: Dict[str, Any] = {"valid_setup": 40, "trend_agreement": 0, "key_level": 0, "second_strategy": 0}

    # 1. Trend agreement (+20)
    want_bias = "BULLISH" if candidate.direction == "BUY" else "BEARISH"
    if htf_bias == want_bias:
        score += 20
        breakdown["trend_agreement"] = 20

    # 2. Key level confluence (+20)
    tol = pips_to_price(key_level_tol_pips, pip_size)
    key_hit_name: Optional[str] = None
    entry = float(candidate.entry)

    hlc = get_previous_day_hlc(df_15m=df_15m, df_1d=df_1d, current_ts=candidate.setup_bar_ts)
    if hlc is not None:
        pivots = compute_daily_pivots(*hlc)
        for name, lvl in all_key_levels(entry, pivots=pivots, round_step_pips=50.0):
            if abs(entry - lvl) <= tol:
                key_hit_name = name
                break

    if key_hit_name is None:
        fib = find_latest_swing_fib(df_15m, trend="UP" if candidate.direction == "BUY" else "DOWN", lookback=40)
        if fib is not None:
            for ratio, lvl in fib.levels.items():
                if abs(entry - lvl) <= tol:
                    key_hit_name = f"Fib_{ratio}"
                    break

    if key_hit_name is None and len(df_15m) >= 20:
        highs, lows = detect_swings(df_15m, left=3, right=3)
        bsl, ssl = find_liquidity_pools(highs, lows, equal_tol_pips=2.0, pip_size=pip_size)
        for pool in bsl + ssl:
            if abs(entry - pool.price) <= tol:
                key_hit_name = f"{pool.kind}_{pool.price:.5f}"
                break

    if key_hit_name is not None:
        score += 20
        breakdown["key_level"] = 20
        breakdown["key_level_match"] = key_hit_name

    # 3. Second strategy agreement within 5 candles (+20)
    agreeing_strat: Optional[str] = None
    for prev in recent_candidates:
        if (
            prev.get("strategy") != candidate.strategy
            and prev.get("direction") == candidate.direction
            and abs(int(candidate.setup_bar_ts) - int(prev.get("ts", 0))) <= agreement_window_secs
        ):
            agreeing_strat = str(prev.get("strategy"))
            break

    if agreeing_strat is not None:
        score += 20
        breakdown["second_strategy"] = 20
        breakdown["agreeing_strategy"] = agreeing_strat

    return min(100, score), breakdown


def build_signal_record(
    candidate: StrategyCandidate,
    score: int,
    lots: float,
    risk_pct: float,
    risk_usd: float,
    now_ts: int,
    regime_name: str = "UNKNOWN",
    confluence_breakdown: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Create standardized eurusd_signals record."""
    iso_now = datetime.fromtimestamp(now_ts, tz=timezone.utc).isoformat()
    slug = candidate.strategy.lower().replace(" ", "_").replace("+", "").replace("/", "_").replace("__", "_")
    dedupe_key = f"{slug}:{candidate.direction}:{candidate.setup_bar_ts}"
    return {
        "id": f"eurusd_{now_ts}_{candidate.direction}_{slug}",
        "symbol": "EUR/USD",
        "strategy": candidate.strategy,
        "setup_type": candidate.metadata.get("setup_type") or candidate.strategy,
        "direction": candidate.direction,
        "entry": candidate.entry,
        "sl": candidate.sl,
        "tp1": candidate.tp1,
        "tp2": candidate.tp2,
        "sl_pips": candidate.sl_pips,
        "tp1_pips": candidate.tp1_pips,
        "tp2_pips": candidate.tp2_pips,
        "rr": candidate.rr,
        "rr_tp2": candidate.metadata.get("rr_tp2", candidate.rr),
        "score": int(score),
        "lots": round(lots, 2),
        "risk_pct": round(risk_pct, 2),
        "risk_usd": round(risk_usd, 2),
        "timeframe": candidate.timeframe,
        "reason": candidate.reason,
        "session": candidate.session,
        "htf_bias": candidate.htf_bias,
        "regime": regime_name,
        "created_at": iso_now,
        "created_ts": int(now_ts),
        "setup_bar_ts": int(candidate.setup_bar_ts),
        "setup_swing_price": candidate.setup_swing_price,
        "dedupe_key": dedupe_key,
        "entry_zone": candidate.entry_zone,
        "entry_touched": bool(candidate.entry_touched),
        "entry_touched_ts": int(now_ts) if candidate.entry_touched else None,
        "status": "active" if candidate.entry_touched else "pending",
        "tp1_hit": False,
        "tp1_hit_ts": None,
        "closed_ts": None,
        "closed_price": None,
        "outcome": None,
        "realized_r": None,
        "realized_pips": None,
        "confluence_breakdown": confluence_breakdown or {},
        # Compatibility aliases for charts/stats components
        "entry_price": candidate.entry,
        "stop_loss": candidate.sl,
        "rr_ratio": candidate.rr,
        "created_iso": iso_now,
    }


def advance_signal_lifecycle(
    active: Dict[str, Any],
    bar_high: float,
    bar_low: float,
    bar_close: float,
    now_ts: int,
    expiry_candles: int = 8,
    cooldown_candles: int = 2,
    tp1_fraction: float = 0.5,
    slippage_pips: float = 0.0,
    bar_secs: int = 900,
    pip_size: float = PIP_SIZE,
) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    """
    Advance a `pending` or `active` EUR/USD signal for one closed bar or live /price tick.
    Status lifecycle:
      pending -> active | sl | invalidated | expired
      active  -> tp1 (partial) | tp2 | sl
    """
    direction = str(active.get("direction", "BUY")).upper()
    is_buy = direction in ("BUY", "LONG")
    entry = float(active.get("entry") or active.get("entry_price") or 0.0)
    sl = float(active.get("sl") or active.get("stop_loss") or 0.0)
    tp1 = float(active.get("tp1") or 0.0)
    tp2 = float(active.get("tp2") or tp1)
    swing_price = float(active.get("setup_swing_price") or sl)
    zone = active.get("entry_zone") or [entry, entry]
    z_bot, z_top = float(zone[0]), float(zone[1])

    step_secs = max(60, int(bar_secs))
    cooldown_secs = max(1, int(cooldown_candles)) * step_secs
    max_pending_secs = max(1, int(expiry_candles)) * step_secs
    status = str(active.get("status", "")).lower()

    if status == "pending":
        touched = bar_low <= z_top and bar_high >= z_bot
        hit_sl = (bar_low <= sl) if is_buy else (bar_high >= sl)
        invalid_swing = (bar_close < swing_price) if is_buy else (bar_close > swing_price)
        hit_tp_before_entry = (bar_high >= tp1 and not touched) if is_buy else (bar_low <= tp1 and not touched)

        if touched and hit_sl:
            r_val, pips_val = compute_leg_outcome(direction, entry, sl, sl, 1.0, slippage_pips, pip_size)
            active["status"] = "sl"
            active["outcome"] = "sl"
            active["entry_touched"] = True
            active["entry_touched_ts"] = now_ts
            active["closed_ts"] = now_ts
            active["closed_price"] = round_price(sl)
            active["realized_r"] = round(r_val, 4)
            active["realized_pips"] = round(pips_val, 1)
            return {
                "action": "signal_sl_hit",
                "signal": active,
                "event": "SL_HIT",
                "cooldown_until_ts": now_ts + cooldown_secs,
            }, {"event": "SL_HIT", "detail": f"Entry touched and SL hit at {sl:.5f}"}

        if hit_sl or invalid_swing:
            active["status"] = "invalidated"
            active["outcome"] = "invalidated"
            active["closed_ts"] = now_ts
            active["closed_price"] = round_price(bar_close)
            active["realized_r"] = 0.0
            active["realized_pips"] = 0.0
            return {
                "action": "signal_invalidated",
                "signal": active,
                "event": "INVALIDATED",
                "cooldown_until_ts": now_ts + cooldown_secs,
            }, {"event": "INVALIDATED", "detail": f"Setup invalidated before entry (close {bar_close:.5f})"}

        if hit_tp_before_entry:
            active["status"] = "expired"
            active["outcome"] = "expired"
            active["closed_ts"] = now_ts
            active["closed_price"] = round_price(bar_close)
            active["realized_r"] = 0.0
            active["realized_pips"] = 0.0
            return {
                "action": "signal_expired",
                "signal": active,
                "event": "EXPIRED",
                "cooldown_until_ts": now_ts + cooldown_secs,
            }, {"event": "EXPIRED", "detail": f"TP1 {tp1:.5f} reached before entry"}

        if (now_ts - int(active.get("created_ts", now_ts))) >= max_pending_secs:
            active["status"] = "expired"
            active["outcome"] = "expired"
            active["closed_ts"] = now_ts
            active["closed_price"] = round_price(bar_close)
            active["realized_r"] = 0.0
            active["realized_pips"] = 0.0
            return {
                "action": "signal_expired",
                "signal": active,
                "event": "EXPIRED",
                "cooldown_until_ts": now_ts + cooldown_secs,
            }, {"event": "EXPIRED", "detail": f"Expired after {expiry_candles} candles without entry"}

        if touched:
            active["status"] = "active"
            active["entry_touched"] = True
            active["entry_touched_ts"] = now_ts
            return {
                "action": "monitoring_active",
                "signal": active,
                "event": "ENTRY_TOUCHED",
            }, {"event": "ENTRY_TOUCHED", "detail": f"Entry triggered near {entry:.5f}"}

        return {"action": "monitoring_pending", "signal": active}, None

    if status == "active":
        tp1_already = bool(active.get("tp1_hit", False))
        eff_sl = entry if tp1_already else sl
        hit_sl = (bar_low <= eff_sl) if is_buy else (bar_high >= eff_sl)
        hit_tp2 = (bar_high >= tp2) if is_buy else (bar_low <= tp2)
        hit_tp1 = (bar_high >= tp1) if is_buy else (bar_low <= tp1)

        if hit_sl:
            if tp1_already:
                r_val, pips_val = compute_partial_outcome(
                    direction, entry, sl, tp1, entry, tp1_fraction, slippage_pips, pip_size
                )
                active["status"] = "tp1"
                active["outcome"] = "tp1"
                event_name = "TP1_HIT"
                detail = f"Partial {tp1_fraction*100:.0f}% TP1 booked; remainder closed at breakeven ({entry:.5f})"
            else:
                r_val, pips_val = compute_leg_outcome(direction, entry, sl, sl, 1.0, slippage_pips, pip_size)
                active["status"] = "sl"
                active["outcome"] = "sl"
                event_name = "SL_HIT"
                detail = f"Stop loss hit at {sl:.5f}"

            active["realized_r"] = round(r_val, 4)
            active["realized_pips"] = round(pips_val, 1)
            active["closed_ts"] = now_ts
            active["closed_price"] = round_price(eff_sl)
            return {
                "action": f"signal_{event_name.lower()}",
                "signal": active,
                "event": event_name,
                "cooldown_until_ts": now_ts + cooldown_secs,
            }, {"event": event_name, "detail": detail}

        if hit_tp2:
            active["tp1_hit"] = True
            if not active.get("tp1_hit_ts"):
                active["tp1_hit_ts"] = now_ts
            r_val, pips_val = compute_partial_outcome(
                direction, entry, sl, tp1, tp2, tp1_fraction, slippage_pips, pip_size
            )
            active["status"] = "tp2"
            active["outcome"] = "tp2"
            active["closed_ts"] = now_ts
            active["closed_price"] = round_price(tp2)
            active["realized_r"] = round(r_val, 4)
            active["realized_pips"] = round(pips_val, 1)
            return {
                "action": "signal_tp2_hit",
                "signal": active,
                "event": "TP2_HIT",
                "cooldown_until_ts": now_ts + cooldown_secs,
            }, {"event": "TP2_HIT", "detail": f"Full target TP2 {tp2:.5f} reached"}

        if hit_tp1 and not tp1_already:
            active["tp1_hit"] = True
            active["tp1_hit_ts"] = now_ts
            r_val, pips_val = compute_partial_outcome(
                direction, entry, sl, tp1, entry, tp1_fraction, slippage_pips, pip_size
            )
            active["realized_r"] = round(r_val, 4)
            active["realized_pips"] = round(pips_val, 1)
            return {
                "action": "signal_tp1_hit",
                "signal": active,
                "event": "TP1_HIT",
            }, {"event": "TP1_HIT", "detail": f"TP1 {tp1:.5f} reached — book 50% and move SL to {entry:.5f}"}

        return {"action": "monitoring_active", "signal": active}, None

    return {"action": "idle"}, None


class EurUsdSignalEngine:
    """
    Phase 1 Signal-Only EUR/USD Engine orchestrating all 6+1 strategies,
    confluence scoring, global risk limits, credit-safe scheduling, and Telegram delivery.
    """

    def __init__(
        self,
        cfg: Optional[AppConfig] = None,
        client: Optional[TwelveDataClient] = None,
        logger: Optional[SignalLogger] = None,
        notifier: Optional[TelegramNotifier] = None,
        bucket_stats: Optional[BucketStatsTracker] = None,
        state_file: Optional[str] = None,
    ):
        self.cfg = cfg or default_config
        self.notifier = notifier or telegram_notifier
        self.client = client or TwelveDataClient(self.cfg.twelvedata, symbol=self.cfg.instrument.symbol)
        # Wire credit-budget 80% warning callback to Telegram
        if self.client.budget.warning_callback is None:
            self.client.budget.warning_callback = lambda msg: self.notifier.send_message(msg)

        self.signal_logger = logger or SignalLogger(self.cfg.signals_log_file)
        if bucket_stats is not None:
            self.bucket_stats = bucket_stats
        else:
            default_bucket_path = (
                self.signal_logger.log_path.parent / "eurusd_bucket_stats.json"
                if logger is not None
                else self.cfg.stats.bucket_stats_file
            )
            self.bucket_stats = BucketStatsTracker(self.cfg.stats, storage_path=default_bucket_path, auto_load=True)

        # Strategies
        self.london_breakout = LondonBreakoutStrategy(self.cfg.strategy.london_breakout, self.cfg.instrument, self.cfg.risk)
        self.ema_pullback = EmaPullbackStrategy(self.cfg.strategy.ema_pullback, self.cfg.instrument)
        self.rsi_bb_reversion = RsiBbReversionStrategy(self.cfg.strategy.rsi_bb_reversion, self.cfg.instrument)
        self.pivot_round = PivotRoundStrategy(self.cfg.strategy.pivot_round, self.cfg.instrument)
        self.macd_ema = MacdEmaStrategy(self.cfg.strategy.macd_ema, self.cfg.instrument)
        self.smc_strategy = SmcStrategy(self.cfg.strategy.smc, self.cfg.strategy, self.cfg.risk, self.cfg.instrument)
        self.harmonics = HarmonicsStrategy(self.cfg.strategy.harmonics, self.cfg.instrument)

        self.symbol: str = self.cfg.instrument.symbol
        self.last_price: float = 0.0
        self.last_cooldown_until_ts: int = 0
        self.last_diagnostic: Dict[str, Any] = {}
        self.last_evaluated_bar_ts: int = 0

        self._state_path = Path(state_file or self.cfg.state_file)
        self._state: Dict[str, Any] = self._load_state()

    def _load_state(self) -> Dict[str, Any]:
        default_state: Dict[str, Any] = {
            "date_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
            "daily_signal_count": 0,
            "consecutive_sl_today": 0,
            "last_signal_per_strategy": {},
            "dedupe_keys": [],
            "recent_candidates": [],
            "daily_summary_sent_date": None,
        }
        if not self._state_path.exists():
            return default_state
        try:
            raw = json.loads(self._state_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                eng = raw.get("engine_state") if "engine_state" in raw else raw
                if isinstance(eng, dict):
                    default_state.update(eng)
        except Exception as exc:
            log.warning("Could not load engine state: %s", exc)
        return default_state

    def _save_state(self) -> None:
        try:
            self._state_path.parent.mkdir(parents=True, exist_ok=True)
            existing: Dict[str, Any] = {}
            if self._state_path.exists():
                try:
                    existing = json.loads(self._state_path.read_text(encoding="utf-8"))
                    if not isinstance(existing, dict):
                        existing = {}
                except Exception:
                    existing = {}
            existing["engine_state"] = self._state
            tmp = self._state_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(existing, indent=2), encoding="utf-8")
            tmp.replace(self._state_path)
        except Exception as exc:
            log.warning("Could not save engine state: %s", exc)

    def _rollover_daily_state(self, now_ts: int) -> None:
        today = datetime.fromtimestamp(now_ts, tz=timezone.utc).strftime("%Y-%m-%d")
        if self._state.get("date_utc") != today:
            self._state["date_utc"] = today
            self._state["daily_signal_count"] = 0
            self._state["consecutive_sl_today"] = 0
            self._state["dedupe_keys"] = self._state.get("dedupe_keys", [])[-50:]
            self._state["recent_candidates"] = []
            self.london_breakout.reset_daily_state()
            self._save_state()

    def export_state(self) -> Dict[str, Any]:
        return dict(self._state)

    def hydrate_state(self, state_doc: Optional[Dict[str, Any]]) -> None:
        if state_doc and isinstance(state_doc, dict):
            self._state.update(state_doc)
            self._save_state()

    def initialize(self) -> None:
        log.info(
            "EurUsdSignalEngine initialized | symbol=%s execution_enabled=%s paper_mode=%s",
            self.symbol,
            self.cfg.execution_enabled,
            self.cfg.paper_mode,
        )

    def _safe_notify_new(self, sig_doc: Dict[str, Any]) -> None:
        try:
            text = self.notifier.format_new_signal(sig_doc)
            self.notifier.send_message(text)
        except Exception as exc:
            log.warning("Telegram new-signal notify failed (non-fatal): %s", exc)

    def _safe_notify_followup(self, sig_doc: Dict[str, Any], event: str, detail: str = "") -> None:
        try:
            text = self.notifier.format_followup(sig_doc, event, detail=detail)
            self.notifier.send_message(text)
        except Exception as exc:
            log.warning("Telegram followup notify failed (non-fatal): %s", exc)

    def _record_closed_outcome_in_state(self, sig_doc: Dict[str, Any]) -> None:
        status = str(sig_doc.get("status", "")).lower()
        if status == "sl":
            self._state["consecutive_sl_today"] = int(self._state.get("consecutive_sl_today", 0)) + 1
        elif status in ("tp1", "tp2"):
            self._state["consecutive_sl_today"] = 0
        self._save_state()

        if status in ("tp1", "tp2", "sl", "expired", "invalidated") and self.bucket_stats is not None:
            try:
                self.bucket_stats.update_from_signal(sig_doc, save=True)
            except Exception as exc:
                log.warning("Incremental bucket stats update skipped: %s", exc)

    def evaluate_active_with_price(self, live_price: float, now_ts: int) -> Optional[Dict[str, Any]]:
        """Evaluate active/pending signal against a /price poll."""
        active_sig = self.signal_logger.get_active_signal()
        if active_sig is None:
            return None
        self.last_price = round_price(live_price)
        bar_secs = 3600 if active_sig.get("timeframe") == "1h" else 900
        update, notif = advance_signal_lifecycle(
            active=active_sig,
            bar_high=live_price,
            bar_low=live_price,
            bar_close=live_price,
            now_ts=now_ts,
            expiry_candles=self.cfg.strategy.signal_expiry_candles,
            cooldown_candles=self.cfg.strategy.signal_cooldown_candles,
            tp1_fraction=self.cfg.risk.tp1_fraction,
            slippage_pips=self.cfg.instrument.slippage_pips,
            bar_secs=bar_secs,
            pip_size=self.cfg.instrument.pip_size,
        )
        if "cooldown_until_ts" in update:
            self.last_cooldown_until_ts = int(update.pop("cooldown_until_ts"))
        if notif is not None:
            self.signal_logger.upsert_signal(active_sig)
            self._record_closed_outcome_in_state(active_sig)
            self._safe_notify_followup(active_sig, notif["event"], notif["detail"])
        return update

    def compute_daily_summary(self, date_utc: Optional[str] = None) -> Dict[str, Any]:
        target_date = date_utc or datetime.now(timezone.utc).strftime("%Y-%m-%d")
        all_sigs = self.signal_logger.list_signals(limit=500)
        day_sigs = [
            s for s in all_sigs
            if str(s.get("created_at", "")).startswith(target_date)
        ]
        resolved = [s for s in day_sigs if str(s.get("status", "")).lower() in ("tp1", "tp2", "sl")]
        wins = [s for s in resolved if float(s.get("realized_r") or 0.0) > 0]
        losses = [s for s in resolved if float(s.get("realized_r") or 0.0) <= 0]
        total_pips = round(sum(float(s.get("realized_pips") or 0.0) for s in resolved), 1)
        net_r = round(sum(float(s.get("realized_r") or 0.0) for s in resolved), 2)
        budget = self.client.budget.snapshot()
        return {
            "date": target_date,
            "datetime": f"{target_date}T21:00:00+00:00",
            "signals": len(day_sigs),
            "resolved": len(resolved),
            "wins": len(wins),
            "losses": len(losses),
            "pips": total_pips,
            "net_r": net_r,
            "credits_used": budget["credits_today"],
            "daily_limit": budget["daily_limit"],
        }

    def maybe_send_daily_summary(self, now_ts: Optional[int] = None) -> Optional[Dict[str, Any]]:
        ts = int(now_ts if now_ts is not None else time.time())
        dt = datetime.fromtimestamp(ts, tz=timezone.utc)
        today = dt.strftime("%Y-%m-%d")
        if self._state.get("daily_summary_sent_date") == today:
            return None
        hh, mm = (int(x) for x in self.cfg.strategy.daily_summary_utc.split(":"))
        if (dt.hour * 60 + dt.minute) < (hh * 60 + mm):
            return None
        # Only send on weekdays or if signals occurred today
        summary = self.compute_daily_summary(today)
        if dt.weekday() >= 5 and summary["signals"] == 0:
            return None
        self._state["daily_summary_sent_date"] = today
        self._save_state()
        self.notifier.send_message(self.notifier.format_daily_summary(summary))
        return summary

    def evaluate_dataframes(
        self,
        df_15m: pd.DataFrame,
        df_1h: Optional[pd.DataFrame],
        df_4h: Optional[pd.DataFrame],
        df_1d: Optional[pd.DataFrame],
        now_ts: int,
    ) -> Dict[str, Any]:
        """
        Pure evaluation method over closed DataFrames (shared by live run_cycle & backtest).
        """
        self._rollover_daily_state(now_ts)
        result: Dict[str, Any] = {
            "timestamp": now_ts,
            "status": "ok",
            "action": "none",
            "mode": "SIGNAL_ONLY",
            "symbol": self.symbol,
        }

        if df_15m is None or df_15m.empty:
            result["status"] = "error"
            result["reason"] = "Empty 15min candle data"
            return result

        bar_high = float(df_15m["high"].iloc[-1])
        bar_low = float(df_15m["low"].iloc[-1])
        bar_close = float(df_15m["close"].iloc[-1])
        bar_ts = int(df_15m["time"].iloc[-1]) if "time" in df_15m.columns else now_ts
        self.last_price = round_price(bar_close)

        regime = detect_regime(df_15m)
        adx_val = float(adx(df_15m, 14).iloc[-1]) if len(df_15m) >= 15 else 0.0
        atr_val = float(atr(df_15m, 14).iloc[-1]) if len(df_15m) >= 15 else 0.0
        atr_pips = round(atr_val / self.cfg.instrument.pip_size, 1)

        # 1. Manage existing active/pending signal first (max 1 active signal at a time)
        active_sig = self.signal_logger.get_active_signal()
        if active_sig is not None:
            bar_secs = 3600 if active_sig.get("timeframe") == "1h" else 900
            update, notif = advance_signal_lifecycle(
                active=active_sig,
                bar_high=bar_high,
                bar_low=bar_low,
                bar_close=bar_close,
                now_ts=now_ts,
                expiry_candles=self.cfg.strategy.signal_expiry_candles,
                cooldown_candles=self.cfg.strategy.signal_cooldown_candles,
                tp1_fraction=self.cfg.risk.tp1_fraction,
                slippage_pips=self.cfg.instrument.slippage_pips,
                bar_secs=bar_secs,
                pip_size=self.cfg.instrument.pip_size,
            )
            if "cooldown_until_ts" in update:
                self.last_cooldown_until_ts = int(update.pop("cooldown_until_ts"))
            if notif is not None:
                self.signal_logger.upsert_signal(active_sig)
                self._record_closed_outcome_in_state(active_sig)
                self._safe_notify_followup(active_sig, notif["event"], notif["detail"])
            result.update(update)
            self.last_diagnostic = {
                "timestamp": now_ts,
                "price": self.last_price,
                "regime": regime.value,
                "adx": round(adx_val, 2),
                "atr": round_price(atr_val),
                "atr_pips": atr_pips,
                "active_signal_id": active_sig.get("id"),
                "status": active_sig.get("status"),
            }
            result["diagnostic"] = self.last_diagnostic
            return result

        # 2. Global daily & cooldown gates
        if now_ts < self.last_cooldown_until_ts:
            rem = self.last_cooldown_until_ts - now_ts
            result["action"] = "cooldown"
            result["reason"] = f"Cooldown active ({rem}s remaining)"
            self.last_diagnostic = {"timestamp": now_ts, "price": self.last_price, "regime": regime.value, "adx": round(adx_val, 2), "atr": round_price(atr_val), "cooldown_sec": rem}
            result["diagnostic"] = self.last_diagnostic
            return result

        if int(self._state.get("consecutive_sl_today", 0)) >= self.cfg.strategy.stop_after_consecutive_sl:
            result["action"] = "daily_stop"
            result["reason"] = f"Stopped for the day after {self._state['consecutive_sl_today']} consecutive SL hits"
            self.last_diagnostic = {"timestamp": now_ts, "price": self.last_price, "regime": regime.value, "adx": round(adx_val, 2), "atr": round_price(atr_val), "reason": result["reason"]}
            result["diagnostic"] = self.last_diagnostic
            return result

        if int(self._state.get("daily_signal_count", 0)) >= self.cfg.strategy.max_signals_per_day:
            result["action"] = "daily_limit"
            result["reason"] = f"Max {self.cfg.strategy.max_signals_per_day} signals/day reached"
            self.last_diagnostic = {"timestamp": now_ts, "price": self.last_price, "regime": regime.value, "adx": round(adx_val, 2), "atr": round_price(atr_val), "reason": result["reason"]}
            result["diagnostic"] = self.last_diagnostic
            return result

        # 3. Session & News Blackout gates
        in_sess, sess_name, sess_weight = get_trading_session(bar_ts, self.cfg.strategy)
        if not in_sess:
            result["action"] = "stay_flat"
            result["reason"] = f"Outside London/NY sessions ({sess_name})"
            self.last_diagnostic = {"timestamp": now_ts, "price": self.last_price, "regime": regime.value, "adx": round(adx_val, 2), "atr": round_price(atr_val), "session": sess_name, "reason": result["reason"]}
            result["diagnostic"] = self.last_diagnostic
            return result

        news_blocked, news_label = is_news_blackout(
            bar_ts,
            events=self.cfg.strategy.news_blackout_events,
            blackout_minutes=self.cfg.strategy.news_blackout_minutes,
        )
        if news_blocked:
            result["action"] = "stay_flat"
            result["reason"] = f"News blackout active: {news_label}"
            self.last_diagnostic = {"timestamp": now_ts, "price": self.last_price, "regime": regime.value, "adx": round(adx_val, 2), "atr": round_price(atr_val), "session": sess_name, "reason": result["reason"]}
            result["diagnostic"] = self.last_diagnostic
            return result

        # 4. Higher Timeframe (4h / 1h) Bias
        eff_4h = df_4h if df_4h is not None and not df_4h.empty else _resample_1h_to_4h(df_1h) if df_1h is not None else None
        htf_bias, bias_meta = determine_htf_bias(df_1h, df_4h=eff_4h, use_ema_filter=True)
        if htf_bias == "NEUTRAL" and df_1h is not None and len(df_1h) >= 50:
            e50 = float(ema(df_1h["close"], 50).iloc[-1])
            e200 = float(ema(df_1h["close"], 200).iloc[-1])
            h_c = float(df_1h["close"].iloc[-1])
            if e50 > e200 and h_c > e50:
                htf_bias = "BULLISH"
            elif e50 < e200 and h_c < e50:
                htf_bias = "BEARISH"

        # 5. Evaluate all enabled strategies
        min_rr = self.cfg.risk.min_rr_ratio
        candidates: List[StrategyCandidate] = []

        lb_traded = self._state.get("last_signal_per_strategy", {}).get("London Breakout") == self._state.get("date_utc")
        for cand in (
            self.london_breakout.evaluate(df_15m, already_traded_today=lb_traded, min_rr=min_rr),
            self.ema_pullback.evaluate(df_15m, df_1h=df_1h, min_rr=min_rr),
            self.rsi_bb_reversion.evaluate(
                df_15m,
                news_events=self.cfg.strategy.news_blackout_events,
                news_blackout_minutes=self.cfg.strategy.news_blackout_minutes,
                min_rr=min_rr,
            ),
            self.pivot_round.evaluate(df_15m, df_1d=df_1d, min_rr=min_rr),
            self.macd_ema.evaluate(df_1h, min_rr=min_rr),
            self.smc_strategy.evaluate_candidate(df_15m, df_1h=df_1h, df_4h=eff_4h),
            self.harmonics.evaluate(df_15m, min_rr=min_rr),
        ):
            if cand is not None:
                cand.session = sess_name
                if cand.htf_bias == "NEUTRAL":
                    cand.htf_bias = htf_bias
                candidates.append(cand)

        # Record recent raw candidates for 5-candle cross-strategy confluence window
        recent = list(self._state.get("recent_candidates") or [])
        cutoff_ts = bar_ts - (10 * 900)
        recent = [r for r in recent if int(r.get("ts", 0)) >= cutoff_ts]
        for c in candidates:
            recent.append({"strategy": c.strategy, "direction": c.direction, "ts": c.setup_bar_ts})
        self._state["recent_candidates"] = recent

        if not candidates:
            smc_reason = self.smc_strategy.last_signal.reason if self.smc_strategy.last_signal else "No strategy triggered"
            result["action"] = "stay_flat"
            result["reason"] = f"Scanning ({sess_name}) — {smc_reason}"
            self.last_diagnostic = {
                "timestamp": now_ts,
                "price": self.last_price,
                "regime": regime.value,
                "adx": round(adx_val, 2),
                "atr": round_price(atr_val),
                "atr_pips": atr_pips,
                "htf_bias": htf_bias,
                "session": sess_name,
                "session_weight": sess_weight,
                "reason": result["reason"],
            }
            result["diagnostic"] = self.last_diagnostic
            self._save_state()
            return result

        # 6. Apply HTF Bias Rule, Min R:R, Dedupe & Confluence Scoring
        dedupe_set = set(self._state.get("dedupe_keys") or [])
        scored_list: List[Tuple[int, StrategyCandidate, Dict[str, Any]]] = []
        rejection_reasons: List[str] = []

        for cand in candidates:
            eff_rr = float(cand.metadata.get("effective_rr", cand.rr))
            if eff_rr + 1e-6 < min_rr:
                rejection_reasons.append(f"{cand.strategy}: R:R {eff_rr:.2f} < {min_rr}")
                continue

            # HTF bias agreement (unless mean-reversion counter-trend exception enabled)
            if self.cfg.strategy.enforce_htf_bias:
                want_bias = "BULLISH" if cand.direction == "BUY" else "BEARISH"
                is_mr_exception = cand.allow_counter_trend and self.cfg.strategy.allow_counter_trend_mean_reversion
                if not is_mr_exception and htf_bias != want_bias:
                    rejection_reasons.append(f"{cand.strategy}: {cand.direction} conflicts with HTF bias {htf_bias}")
                    continue

            slug = cand.strategy.lower().replace(" ", "_").replace("+", "").replace("/", "_").replace("__", "_")
            d_key = f"{slug}:{cand.direction}:{cand.setup_bar_ts}"
            if d_key in dedupe_set:
                rejection_reasons.append(f"{cand.strategy}: duplicate setup {d_key}")
                continue

            c_score, c_breakdown = compute_confluence_score(
                candidate=cand,
                htf_bias=htf_bias,
                df_15m=df_15m,
                df_1d=df_1d,
                recent_candidates=recent,
                pip_size=self.cfg.instrument.pip_size,
            )
            if c_score < self.cfg.strategy.min_confluence_score:
                rejection_reasons.append(f"{cand.strategy}: score {c_score} < {self.cfg.strategy.min_confluence_score}")
                continue

            scored_list.append((c_score, cand, c_breakdown))

        if not scored_list:
            reason_msg = "; ".join(rejection_reasons) if rejection_reasons else "All setups filtered by global rules"
            result["action"] = "stay_flat"
            result["reason"] = reason_msg
            self.last_diagnostic = {
                "timestamp": now_ts,
                "price": self.last_price,
                "regime": regime.value,
                "adx": round(adx_val, 2),
                "atr": round_price(atr_val),
                "htf_bias": htf_bias,
                "session": sess_name,
                "reason": reason_msg,
            }
            result["diagnostic"] = self.last_diagnostic
            self._save_state()
            return result

        # Pick highest confluence score (tie-break by session overlap / effective R:R)
        scored_list.sort(key=lambda item: (item[0], float(item[1].metadata.get("effective_rr", item[1].rr))), reverse=True)
        best_score, best_cand, best_breakdown = scored_list[0]

        risk_pct = (
            self.cfg.risk.default_risk_pct
            if best_score >= self.cfg.strategy.high_conviction_score
            else self.cfg.risk.reduced_risk_pct
        )
        lots, risk_usd = calculate_lots(
            account_balance=self.cfg.risk.account_balance_usd,
            risk_pct=risk_pct,
            sl_pips=best_cand.sl_pips,
            pip_value_per_lot=self.cfg.instrument.pip_value_per_lot_usd,
        )

        sig_doc = build_signal_record(
            candidate=best_cand,
            score=best_score,
            lots=lots,
            risk_pct=risk_pct,
            risk_usd=risk_usd,
            now_ts=now_ts,
            regime_name=regime.value,
            confluence_breakdown=best_breakdown,
        )

        # Persist state & signal
        self._state["daily_signal_count"] = int(self._state.get("daily_signal_count", 0)) + 1
        self._state.setdefault("last_signal_per_strategy", {})[best_cand.strategy] = self._state.get("date_utc")
        dedupe_list = list(self._state.get("dedupe_keys") or [])
        dedupe_list.append(sig_doc["dedupe_key"])
        self._state["dedupe_keys"] = dedupe_list[-100:]
        self._save_state()

        self.signal_logger.upsert_signal(sig_doc)
        self._safe_notify_new(sig_doc)

        result["action"] = "new_signal"
        result["signal"] = sig_doc
        self.last_diagnostic = {
            "timestamp": now_ts,
            "price": self.last_price,
            "regime": regime.value,
            "adx": round(adx_val, 2),
            "atr": round_price(atr_val),
            "atr_pips": atr_pips,
            "htf_bias": htf_bias,
            "session": sess_name,
            "session_weight": sess_weight,
            "active_signal_id": sig_doc["id"],
            "score": best_score,
            "strategy": best_cand.strategy,
        }
        result["diagnostic"] = self.last_diagnostic
        return result

    def run_cycle(self, force_candle_refresh: bool = False) -> Dict[str, Any]:
        """
        Credit-safe live cycle:
        - Skips weekend/holiday forex market closure without errors.
        - Fetches 15min, 1h, 4h, 1day ONLY when a new closed bar is due (or force_candle_refresh).
        - If a signal is active/pending, polls /price at most every 2 minutes for TP/SL detection.
        - Evaluates strategies only when a new closed 15min bar is available (or active signal exists).
        """
        now_ts = int(time.time())
        now_dt = datetime.fromtimestamp(now_ts, tz=timezone.utc)
        market_open, market_reason = is_forex_market_open(now_dt, self.cfg.twelvedata)
        if not market_open and not force_candle_refresh:
            self.last_diagnostic = {
                "timestamp": now_ts,
                "price": self.last_price,
                "market_status": market_reason,
                "reason": f"Forex market closed ({market_reason})",
            }
            return {
                "timestamp": now_ts,
                "status": "ok",
                "action": "market_closed",
                "reason": market_reason,
                "mode": "SIGNAL_ONLY",
                "diagnostic": self.last_diagnostic,
            }

        try:
            # Poll /price at most every 2 minutes ONLY when an active/pending signal exists
            active_sig = self.signal_logger.get_active_signal()
            if active_sig is not None:
                spot = self.client.get_latest_price()
                if spot is not None:
                    price_update = self.evaluate_active_with_price(spot, now_ts)
                    if price_update and price_update.get("action") in (
                        "signal_tp1_hit",
                        "signal_tp2_hit",
                        "signal_sl_hit",
                        "signal_invalidated",
                        "signal_expired",
                        "monitoring_active",
                    ):
                        # If closed or transitioned on live tick, return immediately
                        if price_update.get("action") != "monitoring_active" or price_update.get("event") == "ENTRY_TOUCHED":
                            return {
                                "timestamp": now_ts,
                                "status": "ok",
                                "mode": "SIGNAL_ONLY",
                                **price_update,
                            }

            # Fetch intervals ONLY when closed bar is due (or cached)
            df_15m = self.client.get_candles("15min", force_refresh=force_candle_refresh)
            df_1h = self.client.get_candles("1h", force_refresh=force_candle_refresh)
            df_4h = self.client.get_candles("4h", force_refresh=force_candle_refresh)
            df_1d = self.client.get_candles("1day", force_refresh=force_candle_refresh)

            if df_15m.empty:
                return {
                    "timestamp": now_ts,
                    "status": "ok",
                    "action": "waiting_data",
                    "reason": "No closed 15min EUR/USD candles cached yet",
                    "mode": "SIGNAL_ONLY",
                }

            latest_bar_ts = int(df_15m["time"].iloc[-1]) if "time" in df_15m.columns else now_ts
            if not force_candle_refresh and active_sig is None and latest_bar_ts <= self.last_evaluated_bar_ts:
                self.last_price = round_price(float(df_15m["close"].iloc[-1]))
                return {
                    "timestamp": now_ts,
                    "status": "ok",
                    "action": "idle_between_candles",
                    "reason": "Waiting for next closed 15min candle",
                    "mode": "SIGNAL_ONLY",
                    "diagnostic": self.last_diagnostic,
                }

            res = self.evaluate_dataframes(df_15m=df_15m, df_1h=df_1h, df_4h=df_4h, df_1d=df_1d, now_ts=now_ts)
            self.last_evaluated_bar_ts = latest_bar_ts
            return res
        except Exception as exc:
            log.error("Error in EurUsdSignalEngine cycle: %s", exc)
            return {
                "timestamp": now_ts,
                "status": "error",
                "reason": str(exc),
                "mode": "SIGNAL_ONLY",
            }
