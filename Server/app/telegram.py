"""
Telegram Bot API Notifier for EUR/USD Phase 1 Signal-Only Mode.
- Credentials ONLY from .env (TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID).
- Subscribe-on-/start via webhook + MongoDB/JSON store.
- Rate-limited (max 1 message/sec), timeout & try/except fail-safe.
- Exact EURUSD signal message format with 5 decimals, pips, R:R, score, lots, and disclaimer on first message.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import logging
import os
from pathlib import Path
import re
import threading
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple
import requests

from app.config import config
from app.indicators.core import format_price

log = logging.getLogger("telegram")

_IST = timezone(timedelta(hours=5, minutes=30))
DISCLAIMER_TEXT = "Educational signals. Not investment advice. Past performance does not guarantee future results."


def _format_datetime(ts: Optional[Any] = None) -> str:
    """Format timestamp as readable date & time in UTC and IST."""
    try:
        dt_utc = (
            datetime.fromtimestamp(float(ts), tz=timezone.utc)
            if ts is not None
            else datetime.now(timezone.utc)
        )
    except Exception:
        dt_utc = datetime.now(timezone.utc)
    dt_ist = dt_utc.astimezone(_IST)
    return f"{dt_utc.strftime('%Y-%m-%d %H:%M UTC')} ({dt_ist.strftime('%I:%M %p IST')})"


def _fmt_fx(value: Any) -> str:
    try:
        return format_price(float(value or 0.0), 5)
    except Exception:
        return "0.00000"


class TelegramNotifier:
    def __init__(
        self,
        min_interval_seconds: float = 1.05,
        subscribers_file: Optional[str] = None,
        state_file: Optional[str] = None,
    ):
        self.min_interval = min_interval_seconds
        self._lock = threading.Lock()
        self._last_sent_at = 0.0
        self._detected_chat_id: str = ""
        self._subscribers_path = Path(subscribers_file or config.telegram.subscribers_file)
        self._state_path = Path(state_file or config.state_file)
        self._subscribers: List[str] = []
        self._disclaimer_sent: bool = False
        self._load_subscribers()
        self._load_disclaimer_flag()

    @property
    def bot_token(self) -> str:
        return os.getenv("TELEGRAM_BOT_TOKEN", config.telegram.bot_token).strip()

    @property
    def chat_id(self) -> str:
        ids = self.get_target_chat_ids()
        return ",".join(ids)

    def _parse_env_chat_ids(self) -> List[str]:
        raw = os.getenv("TELEGRAM_CHAT_ID", config.telegram.chat_id).strip()
        if not raw:
            return []
        return [tok.strip() for tok in re.split(r"[\s,;]+", raw) if tok.strip()]

    def _load_subscribers(self) -> None:
        if not self._subscribers_path.exists():
            self._subscribers = []
            return
        try:
            data = json.loads(self._subscribers_path.read_text(encoding="utf-8"))
            if isinstance(data, list):
                self._subscribers = [str(x).strip() for x in data if str(x).strip()]
        except Exception as e:
            log.warning("Could not load Telegram subscribers file %s: %s", self._subscribers_path, e)
            self._subscribers = []

    def _save_subscribers(self) -> None:
        try:
            self._subscribers_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._subscribers_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._subscribers, indent=2), encoding="utf-8")
            tmp.replace(self._subscribers_path)
        except Exception as e:
            log.warning("Could not save Telegram subscribers file %s: %s", self._subscribers_path, e)

    def _load_disclaimer_flag(self) -> None:
        if not self._state_path.exists():
            return
        try:
            raw = json.loads(self._state_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                self._disclaimer_sent = bool(raw.get("telegram_disclaimer_sent", False))
        except Exception:
            pass

    def _mark_disclaimer_sent(self) -> None:
        self._disclaimer_sent = True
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
            existing["telegram_disclaimer_sent"] = True
            tmp = self._state_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(existing, indent=2), encoding="utf-8")
            tmp.replace(self._state_path)
        except Exception:
            pass

    def add_subscriber(self, chat_id: Any) -> bool:
        cid = str(chat_id).strip()
        if not cid:
            return False
        with self._lock:
            is_new = cid not in self._subscribers
            if is_new:
                self._subscribers.append(cid)
                self._save_subscribers()
            return is_new

    def remove_subscriber(self, chat_id: Any) -> bool:
        cid = str(chat_id).strip()
        if not cid:
            return False
        with self._lock:
            if cid in self._subscribers:
                self._subscribers = [x for x in self._subscribers if x != cid]
                self._save_subscribers()
                return True
            return False

    def merge_subscribers(self, chat_ids: Iterable[Any]) -> None:
        with self._lock:
            changed = False
            for item in chat_ids:
                cid = str(item).strip()
                if cid and cid not in self._subscribers:
                    self._subscribers.append(cid)
                    changed = True
            if changed:
                self._save_subscribers()

    def get_target_chat_ids(self) -> List[str]:
        seen = set()
        out: List[str] = []
        with self._lock:
            candidates = self._parse_env_chat_ids() + list(self._subscribers)
            if self._detected_chat_id:
                candidates.append(self._detected_chat_id)
        for cid in candidates:
            if cid and cid not in seen:
                seen.add(cid)
                out.append(cid)
        return out

    def is_configured(self) -> bool:
        return bool(self.bot_token and self.get_target_chat_ids())

    def detect_chat_id(self, timeout: float = 8.0) -> str:
        """Query Telegram getUpdates to find the latest chat_id if no target chats exist."""
        if not self.bot_token:
            return ""
        try:
            url = f"https://api.telegram.org/bot{self.bot_token}/getUpdates"
            res = requests.get(url, timeout=timeout)
            if res.status_code == 200:
                updates = res.json().get("result", [])
                for upd in reversed(updates):
                    msg = upd.get("message") or upd.get("edited_message") or upd.get("channel_post") or {}
                    chat = msg.get("chat") or {}
                    if chat.get("id") is not None:
                        self._detected_chat_id = str(chat["id"])
                        return self._detected_chat_id
        except Exception as e:
            log.warning("Telegram getUpdates failed: %s", e)
        return ""

    def send_to_chat(self, chat_id: Any, text: str, timeout: float = 10.0) -> Tuple[bool, str]:
        """Send a single message to a specific chat_id via Telegram Bot API."""
        if not self.bot_token:
            return False, "TELEGRAM_BOT_TOKEN is not set in Environment (.env)."
        cid = str(chat_id).strip()
        if not cid:
            return False, "Empty chat_id"

        url = f"https://api.telegram.org/bot{self.bot_token}/sendMessage"
        payload = {
            "chat_id": cid,
            "text": text,
            "disable_web_page_preview": True,
        }
        try:
            res = requests.post(url, json=payload, timeout=timeout)
            if res.status_code == 200:
                data = res.json()
                if data.get("ok"):
                    return True, "Sent successfully"
                return False, data.get("description", "Unknown Telegram API error")

            err_detail = res.text[:200]
            log.warning("Telegram HTTP %d for chat %s: %s", res.status_code, cid, err_detail)
            if res.status_code == 400 and "chat not found" in err_detail.lower():
                return (
                    False,
                    f"Chat {cid} not found — open https://t.me/VinithEURUSDForexBot in Telegram and send /start first.",
                )
            return False, f"HTTP {res.status_code}: {err_detail}"
        except Exception as e:
            log.warning("Telegram send exception for chat %s (non-fatal): %s", cid, e)
            return False, str(e)

    def send_message(self, text: str, timeout: float = 10.0) -> Tuple[bool, str]:
        """
        Broadcast a message to all configured & subscribed Telegram chats.
        Rate-limited (<= 1 msg/sec) and fail-safe per recipient.
        Prepends/appends educational disclaimer on the first message delivered.
        """
        if not self.bot_token:
            msg = "TELEGRAM_BOT_TOKEN is not set in Environment (.env)."
            log.debug(msg)
            return False, msg

        targets = self.get_target_chat_ids()
        if not targets:
            self.detect_chat_id(timeout=timeout)
            targets = self.get_target_chat_ids()
        if not targets:
            msg = "No Telegram subscribers yet: open t.me/VinithEURUSDForexBot, send /start, or set TELEGRAM_CHAT_ID."
            log.debug(msg)
            return False, msg

        final_text = text
        if not self._disclaimer_sent and DISCLAIMER_TEXT not in final_text:
            final_text = f"{final_text}\n\n{DISCLAIMER_TEXT}"

        ok_count = 0
        errors: List[str] = []

        with self._lock:
            elapsed = time.monotonic() - self._last_sent_at
            if elapsed < self.min_interval:
                time.sleep(self.min_interval - elapsed)

            for idx, cid in enumerate(targets):
                if idx > 0:
                    time.sleep(0.05)
                ok, detail = self.send_to_chat(cid, final_text, timeout=timeout)
                if ok:
                    ok_count += 1
                else:
                    errors.append(f"{cid}: {detail}")

            self._last_sent_at = time.monotonic()
            if ok_count > 0 and not self._disclaimer_sent:
                self._mark_disclaimer_sent()

        if ok_count > 0:
            log.info("Telegram alert delivered to %d/%d chat(s).", ok_count, len(targets))
            return (True, "Sent successfully") if len(targets) == 1 else (True, f"Delivered to {ok_count}/{len(targets)} chat(s)")

        return False, errors[0] if errors else "Failed to deliver Telegram message"

    @staticmethod
    def format_new_signal(sig: Dict[str, Any]) -> str:
        direction = str(sig.get("direction", "BUY")).upper()
        strategy = str(sig.get("strategy") or "Setup")
        entry = _fmt_fx(sig.get("entry"))
        sl = _fmt_fx(sig.get("sl"))
        tp1 = _fmt_fx(sig.get("tp1"))
        tp2 = _fmt_fx(sig.get("tp2"))
        sl_pips = float(sig.get("sl_pips") or 0.0)
        tp1_pips = float(sig.get("tp1_pips") or 0.0)
        tp2_pips = float(sig.get("tp2_pips") or 0.0)
        rr = float(sig.get("rr") or 0.0)
        score = int(sig.get("score") or 0)
        lots = float(sig.get("lots") or 0.0)
        risk_pct = float(sig.get("risk_pct") or 1.0)
        risk_lbl = f"{risk_pct:g}%"
        reason = sig.get("reason") or "Confluence setup"

        return (
            f"EURUSD {direction} | {strategy}\n"
            f"Entry: {entry}\n"
            f"SL: {sl} ({sl_pips:.1f} pips)\n"
            f"TP1: {tp1} ({tp1_pips:.1f} pips) | TP2: {tp2} ({tp2_pips:.1f} pips)\n"
            f"R:R 1:{rr:.1f} | Score {score}\n"
            f"Lots ({risk_lbl} risk): {lots:.2f}\n"
            f"Reason: {reason}"
        )

    @staticmethod
    def format_followup(sig: Dict[str, Any], event: str, detail: str = "") -> str:
        direction = str(sig.get("direction", "BUY")).upper()
        strategy = str(sig.get("strategy") or "")
        sig_id = sig.get("id", "")
        labels = {
            "ENTRY_TOUCHED": "🎯 ENTRY ZONE TOUCHED",
            "TP1_HIT": "✅ TP1 HIT — Book 50% & move SL to Entry (BE)",
            "TP2_HIT": "🏆 TP2 HIT (FULL TARGET)",
            "SL_HIT": "🛑 STOP LOSS HIT",
            "INVALIDATED": "⚠️ SIGNAL INVALIDATED",
            "EXPIRED": "⌛ SIGNAL EXPIRED",
        }
        header = labels.get(event, f"ℹ️ {event}")
        realized_r = sig.get("realized_r")
        realized_pips = sig.get("realized_pips")
        r_line = ""
        if realized_r is not None and event in ("TP1_HIT", "TP2_HIT", "SL_HIT"):
            p_str = f" ({float(realized_pips):+.1f} pips)" if realized_pips is not None else ""
            r_line = f"\nResult: {float(realized_r):+.2f}R{p_str}"
        detail_line = f"\nDetail: {detail}" if detail else ""
        event_ts = sig.get("closed_ts") or sig.get("tp1_hit_ts") or sig.get("entry_touched_ts")
        return (
            f"{header}\n"
            f"EURUSD {direction} ({strategy}) | Entry: {_fmt_fx(sig.get('entry'))} | SL: {_fmt_fx(sig.get('sl'))}"
            f"{r_line}{detail_line}\n"
            f"Time: {_format_datetime(event_ts)}\n"
            f"ID: {sig_id}"
        )

    @staticmethod
    def format_daily_summary(summary: Dict[str, Any]) -> str:
        return (
            f"📊 EUR/USD Daily Summary ({summary.get('date', 'UTC')})\n"
            f"Signals: {summary.get('signals', 0)} | Wins: {summary.get('wins', 0)} | Losses: {summary.get('losses', 0)}\n"
            f"Pips: {float(summary.get('pips', 0.0)):+.1f} | Net R: {float(summary.get('net_r', 0.0)):+.2f}R\n"
            f"Twelve Data Credits Used: {summary.get('credits_used', 0)}/{summary.get('daily_limit', 800)}"
        )


telegram_notifier = TelegramNotifier()
