"""
EUR/USD Signal Logger & Performance Stats Calculator.
Persists every signal and its outcome (tp1, tp2, sl, expired, invalidated)
to a local JSON file (and MongoDB `eurusd_signals` when connected).
"""
from __future__ import annotations

import json
import logging
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.config import config

log = logging.getLogger("signal_logger")

ACTIVE_STATUSES = ("pending", "active")
RESOLVED_STATUSES = ("tp1", "tp2", "sl")
CLOSED_SKIP_STATUSES = ("expired", "invalidated")


class SignalLogger:
    def __init__(self, log_file: Optional[str] = None):
        self.log_path = Path(log_file or config.signals_log_file)
        self._lock = threading.Lock()
        self._signals: List[Dict[str, Any]] = []
        self._load()

    def _load(self):
        with self._lock:
            if not self.log_path.exists():
                self._signals = []
                return
            try:
                raw = json.loads(self.log_path.read_text(encoding="utf-8"))
                self._signals = raw if isinstance(raw, list) else []
            except Exception as e:
                log.warning("Could not read signals log %s: %s", self.log_path, e)
                self._signals = []

    def _flush(self):
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = self.log_path.with_suffix(".tmp")
            tmp_path.write_text(json.dumps(self._signals, indent=2), encoding="utf-8")
            tmp_path.replace(self.log_path)
        except Exception as e:
            log.error("Failed to persist signals to %s: %s", self.log_path, e)

    def upsert_signal(self, signal_doc: Dict[str, Any]):
        """Insert a new signal or update an existing one by id."""
        with self._lock:
            sig_id = signal_doc.get("id")
            for idx, existing in enumerate(self._signals):
                if existing.get("id") == sig_id:
                    self._signals[idx] = dict(signal_doc)
                    self._flush()
                    return
            self._signals.insert(0, dict(signal_doc))
            self._flush()

    def get_active_signal(self) -> Optional[Dict[str, Any]]:
        """Return the active (`pending` or `active`) signal if one exists."""
        with self._lock:
            for s in self._signals:
                if str(s.get("status", "")).lower() in ACTIVE_STATUSES:
                    return dict(s)
        return None

    def get_latest_signal(self) -> Optional[Dict[str, Any]]:
        with self._lock:
            return dict(self._signals[0]) if self._signals else None

    def list_signals(
        self,
        limit: int = 100,
        offset: int = 0,
        status: Optional[str] = None,
        strategy: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._signals
            if status:
                st_low = status.lower()
                rows = [s for s in rows if str(s.get("status", "")).lower() == st_low]
            if strategy:
                strat_low = strategy.lower()
                rows = [s for s in rows if str(s.get("strategy", "")).lower() == strat_low]
            return [dict(s) for s in rows[max(0, offset) : max(0, offset) + limit]]

    def count_signals(self, status: Optional[str] = None, strategy: Optional[str] = None) -> int:
        with self._lock:
            rows = self._signals
            if status:
                st_low = status.lower()
                rows = [s for s in rows if str(s.get("status", "")).lower() == st_low]
            if strategy:
                strat_low = strategy.lower()
                rows = [s for s in rows if str(s.get("strategy", "")).lower() == strat_low]
            return len(rows)

    def compute_stats(self) -> Dict[str, Any]:
        """Compute Phase 1 win rate, average RR, net R, total pips, profit factor, and max drawdown (in R)."""
        with self._lock:
            all_sigs = [dict(s) for s in self._signals]

        total = len(all_sigs)
        active = [s for s in all_sigs if str(s.get("status", "")).lower() in ACTIVE_STATUSES]
        resolved_trades = [s for s in all_sigs if str(s.get("status", "")).lower() in RESOLVED_STATUSES]
        expired = [s for s in all_sigs if str(s.get("status", "")).lower() in CLOSED_SKIP_STATUSES]

        wins = [s for s in resolved_trades if float(s.get("realized_r") or 0.0) > 0]
        losses = [s for s in resolved_trades if float(s.get("realized_r") or 0.0) <= 0]

        win_rate = (len(wins) / len(resolved_trades) * 100.0) if resolved_trades else 0.0
        avg_realized_r = (
            sum(float(s.get("realized_r") or 0.0) for s in resolved_trades) / len(resolved_trades)
            if resolved_trades
            else 0.0
        )
        avg_planned_rr = (
            sum(float(s.get("rr") or s.get("rr_ratio") or 0.0) for s in all_sigs) / total
            if total
            else 0.0
        )
        total_pips = sum(float(s.get("realized_pips") or 0.0) for s in resolved_trades)

        gross_win_r = sum(float(s.get("realized_r") or 0.0) for s in wins)
        gross_loss_r = abs(sum(float(s.get("realized_r") or 0.0) for s in losses))
        profit_factor = round(gross_win_r / gross_loss_r, 2) if gross_loss_r > 0 else (round(gross_win_r, 2) if gross_win_r > 0 else 0.0)

        chronological = sorted(resolved_trades, key=lambda s: s.get("closed_ts") or s.get("created_ts") or 0)
        cum_r = 0.0
        peak_r = 0.0
        max_dd_r = 0.0
        for s in chronological:
            cum_r += float(s.get("realized_r") or 0.0)
            if cum_r > peak_r:
                peak_r = cum_r
            dd = peak_r - cum_r
            if dd > max_dd_r:
                max_dd_r = dd

        by_strategy: Dict[str, Dict[str, Any]] = {}
        for s in all_sigs:
            k = str(s.get("strategy") or "Unknown")
            bucket = by_strategy.setdefault(k, {"signals": 0, "resolved": 0, "wins": 0, "losses": 0, "net_r": 0.0, "pips": 0.0})
            bucket["signals"] += 1
            if str(s.get("status", "")).lower() in RESOLVED_STATUSES:
                r_val = float(s.get("realized_r") or 0.0)
                p_val = float(s.get("realized_pips") or 0.0)
                bucket["resolved"] += 1
                bucket["net_r"] = round(bucket["net_r"] + r_val, 4)
                bucket["pips"] = round(bucket["pips"] + p_val, 1)
                if r_val > 0:
                    bucket["wins"] += 1
                else:
                    bucket["losses"] += 1

        return {
            "total_signals": total,
            "active_count": len(active),
            "resolved_trades": len(resolved_trades),
            "wins": len(wins),
            "losses": len(losses),
            "expired_or_invalidated": len(expired),
            "win_rate_pct": round(win_rate, 2),
            "average_rr": round(avg_realized_r, 2),
            "average_planned_rr": round(avg_planned_rr, 2),
            "net_r": round(cum_r, 2),
            "total_pips": round(total_pips, 1),
            "profit_factor": profit_factor,
            "max_drawdown_r": round(max_dd_r, 2),
            "by_strategy": by_strategy,
        }
