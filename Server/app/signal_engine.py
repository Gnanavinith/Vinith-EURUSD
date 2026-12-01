"""
Signal-Only Engine (Phase 1):
Monitors BTCUSD read-only market data, generates SMC signals with SL/TP1/TP2,
tracks active signal lifecycle (entry touched, TP1/TP2 hit, SL hit, expiry/invalidation),
enforces single-active-signal + cooldown rules, logs signals/stats, and notifies Telegram.
Never places, modifies, or cancels exchange orders.
"""
from datetime import datetime, timezone
import logging
import time
from typing import Any, Dict, Optional
import pandas as pd

from app.config import AppConfig
from app.delta_client import DeltaClient
from app.regime import detect_regime, MarketRegime
from app.strategies.smc import SmcStrategy
from app.signal_logger import SignalLogger
from app.telegram import TelegramNotifier, telegram_notifier
from app.indicators import atr, adx, rolling_percentile, bollinger_bands, ema

log = logging.getLogger("signal_engine")


class SignalOnlyEngine:
    def __init__(
        self,
        cfg: AppConfig,
        client: DeltaClient,
        logger: Optional[SignalLogger] = None,
        notifier: Optional[TelegramNotifier] = None,
    ):
        self.cfg = cfg
        self.client = client
        self.signal_logger = logger or SignalLogger(cfg.signals_log_file)
        self.notifier = notifier or telegram_notifier
        self.smc_strategy = SmcStrategy(cfg.strategy, cfg.risk)

        self.btc_product_id: Optional[int] = None
        self.btc_symbol: str = cfg.strategy.symbol or "BTCUSD"
        self.last_cooldown_until_ts: int = 0
        self.last_price: float = 0.0
        self.last_diagnostic: Dict[str, Any] = {}

    def initialize(self):
        """Read-only initialization (discovers BTCUSD product ID without auth calls)."""
        self.btc_product_id = self.client.get_btc_product_id()
        self.btc_symbol = self.client._btc_symbol
        log.info(
            "SignalOnlyEngine initialized (product_id=%d, symbol=%s, execution_enabled=%s)",
            self.btc_product_id,
            self.btc_symbol,
            self.cfg.execution_enabled,
        )

    def _safe_notify_new(self, sig_doc: Dict[str, Any]) -> None:
        text = self.notifier.format_new_signal(sig_doc)
        self.notifier.send_message(text)

    def _safe_notify_followup(self, sig_doc: Dict[str, Any], event: str, detail: str = "") -> None:
        text = self.notifier.format_followup(sig_doc, event, detail=detail)
        self.notifier.send_message(text)

    def _evaluate_active_signal(
        self,
        active: Dict[str, Any],
        bar_high: float,
        bar_low: float,
        bar_close: float,
        now_ts: int,
    ) -> Dict[str, Any]:
        """Advance PENDING_ENTRY or ACTIVE signal state on latest candle / live price."""
        direction = str(active["direction"]).upper()
        is_long = direction == "LONG"
        sl = float(active["stop_loss"])
        tp1 = float(active["tp1"])
        tp2 = float(active["tp2"])
        entry_price = float(active["entry_price"])
        zone = active.get("entry_zone") or [entry_price, entry_price]
        zone_bottom, zone_top = float(zone[0]), float(zone[1])
        rr1 = float(active.get("rr_ratio") or 2.0)
        rr2 = float(active.get("rr_tp2") or 3.0)
        cooldown_secs = max(1, self.cfg.strategy.signal_cooldown_bars) * 900
        max_pending_secs = max(1, self.cfg.strategy.signal_expiry_bars) * 900

        # 1. Pending Entry lifecycle (price hasn't tapped the FVG/OB zone yet)
        if active["status"] == "PENDING_ENTRY":
            hit_sl = (bar_low <= sl or bar_close < zone_bottom) if is_long else (bar_high >= sl or bar_close > zone_top)
            hit_tp = (bar_high >= tp1) if is_long else (bar_low <= tp1)

            if hit_sl:
                active["status"] = "INVALIDATED"
                active["outcome"] = "INVALIDATED"
                active["closed_ts"] = now_ts
                active["closed_price"] = bar_close
                active["realized_r"] = 0.0
                self.signal_logger.upsert_signal(active)
                self.last_cooldown_until_ts = now_ts + cooldown_secs
                self._safe_notify_followup(active, "INVALIDATED", "Setup invalidated / SL breached before entry")
                return {"action": "signal_invalidated", "signal": active, "event": "INVALIDATED"}

            if hit_tp:
                active["status"] = "EXPIRED"
                active["outcome"] = "EXPIRED"
                active["closed_ts"] = now_ts
                active["closed_price"] = bar_close
                active["realized_r"] = 0.0
                self.signal_logger.upsert_signal(active)
                self.last_cooldown_until_ts = now_ts + cooldown_secs
                self._safe_notify_followup(active, "EXPIRED", "TP1 reached before entry zone retracement")
                return {"action": "signal_expired", "signal": active, "event": "EXPIRED"}

            if (now_ts - int(active.get("created_ts", now_ts))) >= max_pending_secs:
                active["status"] = "EXPIRED"
                active["outcome"] = "EXPIRED"
                active["closed_ts"] = now_ts
                active["closed_price"] = bar_close
                active["realized_r"] = 0.0
                self.signal_logger.upsert_signal(active)
                self.last_cooldown_until_ts = now_ts + cooldown_secs
                self._safe_notify_followup(active, "EXPIRED", "Max pending window elapsed without entry")
                return {"action": "signal_expired", "signal": active, "event": "EXPIRED"}

            # Did price touch the entry zone?
            touched = bar_low <= zone_top and bar_high >= zone_bottom
            if touched:
                active["status"] = "ACTIVE"
                active["entry_touched"] = True
                active["entry_touched_ts"] = now_ts
                self.signal_logger.upsert_signal(active)
                self._safe_notify_followup(active, "ENTRY_TOUCHED", f"Price entered zone [{zone_bottom:,.0f} - {zone_top:,.0f}]")
                # Continue checking if same bar hit SL/TP after touching
            else:
                return {"action": "monitoring_pending", "signal": active}

        # 2. Active Signal lifecycle (entry zone was touched)
        if active["status"] == "ACTIVE":
            tp1_already_hit = bool(active.get("tp1_hit", False))
            effective_sl = entry_price if tp1_already_hit else sl
            hit_sl = (bar_low <= effective_sl) if is_long else (bar_high >= effective_sl)
            hit_tp2 = (bar_high >= tp2) if is_long else (bar_low <= tp2)
            hit_tp1 = (bar_high >= tp1) if is_long else (bar_low <= tp1)

            if hit_sl:
                if tp1_already_hit:
                    active["status"] = "TP1_HIT"
                    active["outcome"] = "TP1_HIT"
                    active["realized_r"] = round(rr1, 2)
                    detail = "Breakeven stop triggered after TP1 secured"
                    event_name = "TP1_HIT"
                else:
                    active["status"] = "SL_HIT"
                    active["outcome"] = "SL_HIT"
                    active["realized_r"] = -1.0
                    detail = f"Stop loss hit at {sl:,.0f}"
                    event_name = "SL_HIT"
                active["closed_ts"] = now_ts
                active["closed_price"] = effective_sl
                self.signal_logger.upsert_signal(active)
                self.last_cooldown_until_ts = now_ts + cooldown_secs
                self._safe_notify_followup(active, event_name, detail)
                return {"action": f"signal_{event_name.lower()}", "signal": active, "event": event_name}

            if hit_tp2:
                active["tp1_hit"] = True
                if not active.get("tp1_hit_ts"):
                    active["tp1_hit_ts"] = now_ts
                active["status"] = "TP2_HIT"
                active["outcome"] = "TP2_HIT"
                active["closed_ts"] = now_ts
                active["closed_price"] = tp2
                active["realized_r"] = round(rr2, 2)
                self.signal_logger.upsert_signal(active)
                self.last_cooldown_until_ts = now_ts + cooldown_secs
                self._safe_notify_followup(active, "TP2_HIT", f"Final liquidity pool target {tp2:,.0f} reached")
                return {"action": "signal_tp2_hit", "signal": active, "event": "TP2_HIT"}

            if hit_tp1 and not tp1_already_hit:
                active["tp1_hit"] = True
                active["tp1_hit_ts"] = now_ts
                active["realized_r"] = round(rr1, 2)
                self.signal_logger.upsert_signal(active)
                self._safe_notify_followup(active, "TP1_HIT", f"TP1 {tp1:,.0f} reached (+{rr1:.1f}R); tracking TP2 {tp2:,.0f}")
                return {"action": "signal_tp1_hit", "signal": active, "event": "TP1_HIT"}

            return {"action": "monitoring_active", "signal": active}

        return {"action": "idle"}

    def run_cycle(self) -> Dict[str, Any]:
        """Run one read-only analysis + signal lifecycle cycle."""
        if self.btc_product_id is None:
            self.initialize()

        now_ts = int(time.time())
        result: Dict[str, Any] = {"timestamp": now_ts, "status": "ok", "action": "none", "mode": "SIGNAL_ONLY"}

        try:
            df_15m = self.client.get_candles(symbol=self.btc_symbol, resolution="15m", limit=200)
            df_1h = self.client.get_candles(symbol=self.btc_symbol, resolution="1h", limit=120)

            if df_15m.empty:
                result["status"] = "error"
                result["reason"] = "Empty 15m candle data"
                return result

            bar_high = float(df_15m["high"].iloc[-1])
            bar_low = float(df_15m["low"].iloc[-1])
            bar_close = float(df_15m["close"].iloc[-1])

            # Incorporate latest live ticker price if available (read-only)
            try:
                ticker = self.client.get_ticker(self.btc_symbol)
                live_p = float(ticker.get("mark_price") or ticker.get("close") or bar_close)
                self.last_price = live_p
                bar_high = max(bar_high, live_p)
                bar_low = min(bar_low, live_p)
                bar_close = live_p
            except Exception:
                self.last_price = bar_close

            regime = detect_regime(df_15m)
            adx_val = float(adx(df_15m, 14).iloc[-1]) if len(df_15m) >= 15 else 0.0
            atr_val = float(atr(df_15m, 14).iloc[-1]) if len(df_15m) >= 15 else 0.0

            # 1. Monitor existing active signal (no duplicate signals while active)
            active_sig = self.signal_logger.get_active_signal()
            if active_sig is not None:
                update = self._evaluate_active_signal(active_sig, bar_high, bar_low, bar_close, now_ts)
                result.update(update)
                result["diagnostic"] = {
                    "timestamp": now_ts,
                    "price": self.last_price,
                    "regime": regime.value,
                    "adx": round(adx_val, 2),
                    "atr": round(atr_val, 2),
                    "active_signal_id": active_sig.get("id"),
                    "status": active_sig.get("status"),
                }
                self.last_diagnostic = result["diagnostic"]
                return result

            # 2. Enforce post-signal cooldown
            if now_ts < self.last_cooldown_until_ts:
                rem = self.last_cooldown_until_ts - now_ts
                result["action"] = "cooldown"
                result["reason"] = f"Cooldown active ({rem}s remaining)"
                result["diagnostic"] = {"timestamp": now_ts, "price": self.last_price, "regime": regime.value, "cooldown_sec": rem}
                self.last_diagnostic = result["diagnostic"]
                return result

            # 3. Evaluate SMC setup for a fresh signal
            if regime in (MarketRegime.CHAOS, MarketRegime.UNKNOWN):
                result["action"] = "stay_flat"
                result["reason"] = f"Regime is {regime.value} (Blocked)"
                self.last_diagnostic = {"timestamp": now_ts, "price": self.last_price, "regime": regime.value, "reason": result["reason"]}
                return result

            smc_sig = self.smc_strategy.evaluate(df_15m, df_1h, allow_pending_zone=True)
            result["smc"] = smc_sig.to_dict()

            if smc_sig.action == "flat":
                result["action"] = "stay_flat"
                result["reason"] = smc_sig.reason
                self.last_diagnostic = {
                    "timestamp": now_ts,
                    "price": self.last_price,
                    "regime": regime.value,
                    "smc": smc_sig.to_dict(),
                }
                return result

            # 4. Build & persist new Signal
            direction = smc_sig.action.upper()  # LONG or SHORT
            iso_now = datetime.fromtimestamp(now_ts, tz=timezone.utc).isoformat()
            sig_doc = {
                "id": f"sig_{now_ts}_{direction}",
                "symbol": self.btc_symbol,
                "timeframe": self.cfg.strategy.timeframe,
                "direction": direction,
                "status": "ACTIVE" if smc_sig.entry_touched else "PENDING_ENTRY",
                "setup_type": smc_sig.setup_type,
                "htf_bias": smc_sig.htf_bias,
                "session": smc_sig.session,
                "entry_price": smc_sig.entry_price,
                "entry_zone": smc_sig.entry_zone,
                "entry_touched": smc_sig.entry_touched,
                "entry_touched_ts": now_ts if smc_sig.entry_touched else None,
                "stop_loss": smc_sig.stop_loss,
                "tp1": smc_sig.take_profit,
                "tp2": smc_sig.tp2,
                "rr_ratio": smc_sig.rr_ratio,
                "rr_tp2": smc_sig.rr_tp2,
                "reason": smc_sig.reason,
                "created_ts": now_ts,
                "created_iso": iso_now,
                "tp1_hit": False,
                "tp1_hit_ts": None,
                "closed_ts": None,
                "closed_price": None,
                "outcome": None,
                "realized_r": None,
            }

            self.signal_logger.upsert_signal(sig_doc)
            self._safe_notify_new(sig_doc)

            result["action"] = "new_signal"
            result["signal"] = sig_doc
            self.last_diagnostic = {
                "timestamp": now_ts,
                "price": self.last_price,
                "regime": regime.value,
                "smc": smc_sig.to_dict(),
                "active_signal_id": sig_doc["id"],
            }
            return result

        except Exception as e:
            log.error("Error in SignalOnlyEngine cycle: %s", e)
            result["status"] = "error"
            result["reason"] = str(e)
            return result
