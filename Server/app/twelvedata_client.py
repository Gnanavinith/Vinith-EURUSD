"""
Twelve Data Market Data Client for EUR/USD (Read-Only, Phase 1 Signal-Only).

Features:
- Fetches OHLC candles via GET /time_series (5min, 15min, 1h, 4h, 1day) and live price via GET /price.
- Never calls Twelve Data indicator endpoints (all indicators computed locally).
- Drops the latest candle if still forming (datetime + interval > now UTC) to prevent repainting.
- Skips weekend/holiday forex market closures (Fri ~22:00 UTC to Sun ~22:00 UTC) without errors.
- Enforces Basic plan credit budget (8 credits/min, 800 credits/day, hard stop at 80% = 640/day),
  8s minimum call stagger, 2-min /price poll cadence when a signal is active (cap 300/day),
  daily 00:00 UTC reset, and single daily Telegram warning when budget cap is reached.
- Caches candles locally (CSV) and in MongoDB (`eurusd_candles`) so restarts do not refetch history.
"""
from __future__ import annotations

from collections import deque
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import threading
import time
from typing import Any, Callable, Deque, Dict, List, Optional, Tuple

import pandas as pd
import requests

from app.config import TwelveDataConfig, config

log = logging.getLogger("twelvedata")

_INTERVAL_SECONDS: Dict[str, int] = {
    "1min": 60,
    "5min": 300,
    "15min": 900,
    "30min": 1800,
    "1h": 3600,
    "4h": 14400,
    "1day": 86400,
    # Normalize aliases just in case
    "5m": 300,
    "15m": 900,
    "4H": 14400,
    "1H": 3600,
    "1d": 86400,
}

_CANONICAL_INTERVAL: Dict[str, str] = {
    "5m": "5min",
    "5min": "5min",
    "15m": "15min",
    "15min": "15min",
    "1h": "1h",
    "1H": "1h",
    "4h": "4h",
    "4H": "4h",
    "1d": "1day",
    "1day": "1day",
}


class TwelveDataError(Exception):
    """Raised when Twelve Data returns an error payload or unrecoverable HTTP error."""

    def __init__(self, message: str, code: Optional[int] = None, is_rate_limit: bool = False):
        super().__init__(message)
        self.code = code
        self.is_rate_limit = is_rate_limit


def canonical_interval(interval: str) -> str:
    return _CANONICAL_INTERVAL.get(interval.strip(), interval.strip())


def interval_to_seconds(interval: str) -> int:
    canon = canonical_interval(interval)
    if canon not in _INTERVAL_SECONDS:
        raise ValueError(f"Unsupported Twelve Data interval: {interval}")
    return _INTERVAL_SECONDS[canon]


def _parse_hhmm(hhmm: str, default_minutes: int) -> int:
    try:
        parts = hhmm.strip().split(":")
        return int(parts[0]) * 60 + int(parts[1])
    except Exception:
        return default_minutes


def is_forex_market_open(
    now_utc: Optional[datetime] = None,
    cfg: Optional[TwelveDataConfig] = None,
) -> Tuple[bool, str]:
    """
    Forex spot market hours in UTC:
    Closed from Friday ~22:00 UTC to Sunday ~22:00 UTC, and on configured UTC holiday dates.
    """
    td_cfg = cfg or config.twelvedata
    if not td_cfg.skip_weekend_closure:
        return True, "MARKET_HOURS_FILTER_DISABLED"

    dt = now_utc or datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)

    date_str = dt.strftime("%Y-%m-%d")
    if date_str in (td_cfg.holidays_utc or []):
        return False, f"HOLIDAY({date_str})"

    wd = dt.weekday()  # Mon=0 .. Fri=4, Sat=5, Sun=6
    mins = dt.hour * 60 + dt.minute
    fri_close = _parse_hhmm(td_cfg.friday_close_utc, 22 * 60)
    sun_open = _parse_hhmm(td_cfg.sunday_open_utc, 22 * 60)

    if wd == 4 and mins >= fri_close:
        return False, f"WEEKEND_CLOSED(Fri {dt.strftime('%H:%M')} UTC)"
    if wd == 5:
        return False, "WEEKEND_CLOSED(Saturday)"
    if wd == 6 and mins < sun_open:
        return False, f"WEEKEND_CLOSED(Sun {dt.strftime('%H:%M')} UTC)"
    return True, "OPEN"


def parse_twelvedata_datetime(dt_str: str) -> int:
    """Parse Twelve Data UTC datetime string ('YYYY-MM-DD HH:MM:SS' or 'YYYY-MM-DD') to epoch seconds."""
    ts = pd.to_datetime(dt_str, utc=True)
    return int(ts.timestamp())


def drop_forming_candle(
    df: pd.DataFrame,
    interval: str,
    now_ts: Optional[float] = None,
) -> pd.DataFrame:
    """
    Ensure signals use CLOSED candles only.
    Drops any trailing candle whose (open_time + interval_seconds) > now_ts.
    """
    if df is None or df.empty or "time" not in df.columns:
        return df if df is not None else pd.DataFrame()
    secs = interval_to_seconds(interval)
    ref_ts = float(now_ts if now_ts is not None else time.time())
    mask = (df["time"].astype(float) + float(secs)) <= ref_ts
    return df.loc[mask].reset_index(drop=True)


class CreditBudgetTracker:
    """
    Tracks Twelve Data API credits per minute and per UTC day.
    - Hard stops at 80% of daily limit (default 640 / 800).
    - Tracks /price calls separately (cap 300 / day).
    - Enforces minimum 8-second stagger between requests.
    - Fires warning_callback at most once per UTC day when budget limit is hit.
    """

    def __init__(
        self,
        daily_limit: int = 800,
        minute_limit: int = 8,
        daily_budget_pct: float = 0.80,
        min_call_interval_sec: float = 8.0,
        daily_price_cap: int = 300,
        state_file: Optional[str] = None,
        warning_callback: Optional[Callable[[str], None]] = None,
        clock_fn: Callable[[], float] = time.time,
        mono_fn: Callable[[], float] = time.monotonic,
        sleep_fn: Callable[[float], None] = time.sleep,
    ):
        self.daily_limit = int(daily_limit)
        self.minute_limit = int(minute_limit)
        self.daily_budget_pct = float(daily_budget_pct)
        self.daily_soft_cap = max(1, int(self.daily_limit * self.daily_budget_pct))
        self.min_call_interval_sec = float(min_call_interval_sec)
        self.daily_price_cap = int(daily_price_cap)
        self.state_path = Path(state_file) if state_file else None
        self.warning_callback = warning_callback
        self._clock = clock_fn
        self._mono = mono_fn
        self._sleep = sleep_fn
        self._lock = threading.Lock()

        self.date_utc: str = self._today_utc()
        self.credits_today: int = 0
        self.price_calls_today: int = 0
        self.warning_sent_date: Optional[str] = None
        self.last_call_mono: float = 0.0
        self._minute_calls: Deque[float] = deque()
        self._last_interval_fetch: Dict[str, int] = {}
        self._last_price_poll_ts: float = 0.0

        self._load()

    def _today_utc(self) -> str:
        return datetime.fromtimestamp(self._clock(), tz=timezone.utc).strftime("%Y-%m-%d")

    def _rollover_if_needed_locked(self) -> None:
        today = self._today_utc()
        if today != self.date_utc:
            self.date_utc = today
            self.credits_today = 0
            self.price_calls_today = 0
            self.warning_sent_date = None

    def _load(self) -> None:
        if not self.state_path or not self.state_path.exists():
            return
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
            cb = raw.get("credit_budget") if isinstance(raw, dict) and "credit_budget" in raw else raw
            if isinstance(cb, dict):
                today = self._today_utc()
                if cb.get("date_utc") == today:
                    self.date_utc = today
                    self.credits_today = int(cb.get("credits_today", 0))
                    self.price_calls_today = int(cb.get("price_calls_today", 0))
                    self.warning_sent_date = cb.get("warning_sent_date")
                    self._last_interval_fetch = {
                        str(k): int(v) for k, v in (cb.get("last_interval_fetch") or {}).items()
                    }
        except Exception as exc:
            log.warning("Could not load credit budget state: %s", exc)

    def _save_locked(self) -> None:
        if not self.state_path:
            return
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            existing: Dict[str, Any] = {}
            if self.state_path.exists():
                try:
                    existing = json.loads(self.state_path.read_text(encoding="utf-8"))
                    if not isinstance(existing, dict):
                        existing = {}
                except Exception:
                    existing = {}
            existing["credit_budget"] = self.snapshot_locked()
            tmp = self.state_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(existing, indent=2), encoding="utf-8")
            tmp.replace(self.state_path)
        except Exception as exc:
            log.warning("Could not save credit budget state: %s", exc)

    def snapshot_locked(self) -> Dict[str, Any]:
        now_m = self._mono()
        while self._minute_calls and (now_m - self._minute_calls[0]) >= 60.0:
            self._minute_calls.popleft()
        return {
            "date_utc": self.date_utc,
            "credits_today": self.credits_today,
            "daily_soft_cap": self.daily_soft_cap,
            "daily_limit": self.daily_limit,
            "remaining_safe_credits": max(0, self.daily_soft_cap - self.credits_today),
            "credits_last_minute": len(self._minute_calls),
            "minute_limit": self.minute_limit,
            "price_calls_today": self.price_calls_today,
            "daily_price_cap": self.daily_price_cap,
            "warning_sent_date": self.warning_sent_date,
            "last_interval_fetch": dict(self._last_interval_fetch),
        }

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            self._rollover_if_needed_locked()
            return self.snapshot_locked()

    def _emit_daily_warning(self, message: str) -> None:
        if self.warning_sent_date == self.date_utc:
            return
        self.warning_sent_date = self.date_utc
        self._save_locked()
        log.warning(message)
        if self.warning_callback is not None:
            try:
                self.warning_callback(message)
            except Exception as exc:
                log.warning("Credit budget warning callback failed: %s", exc)

    def acquire(self, endpoint: str, cost: int = 1) -> Tuple[bool, str]:
        """
        Check daily 80% budget & minute cap, stagger by min_call_interval_sec,
        and reserve `cost` credits if allowed.
        """
        wait_needed = 0.0
        warning_to_send: Optional[str] = None

        with self._lock:
            self._rollover_if_needed_locked()
            if self.credits_today + cost > self.daily_soft_cap:
                msg = (
                    f"⚠️ Twelve Data credit budget guard: {self.credits_today}/{self.daily_limit} "
                    f"credits used today (80% cap = {self.daily_soft_cap}). Skipping {endpoint} until 00:00 UTC."
                )
                if self.warning_sent_date != self.date_utc:
                    self.warning_sent_date = self.date_utc
                    self._save_locked()
                    warning_to_send = msg
            elif endpoint == "/price" and self.price_calls_today + 1 > self.daily_price_cap:
                return False, "daily_price_cap_reached"
            else:
                now_m = self._mono()
                if self.last_call_mono > 0 and self.min_call_interval_sec > 0:
                    elapsed = now_m - self.last_call_mono
                    if elapsed < self.min_call_interval_sec:
                        wait_needed = max(wait_needed, self.min_call_interval_sec - elapsed)

                # Prune calls older than 60s
                while self._minute_calls and (now_m + wait_needed - self._minute_calls[0]) >= 60.0:
                    self._minute_calls.popleft()

                if len(self._minute_calls) >= self.minute_limit:
                    oldest = self._minute_calls[0]
                    wait_for_min = max(0.0, 60.5 - (now_m - oldest))
                    wait_needed = max(wait_needed, wait_for_min)

        if warning_to_send:
            log.warning(warning_to_send)
            if self.warning_callback is not None:
                try:
                    self.warning_callback(warning_to_send)
                except Exception as exc:
                    log.warning("Credit budget warning callback failed: %s", exc)
            return False, "daily_80pct_budget_reached"

        # If already warned today and still over daily cap
        with self._lock:
            if self.credits_today + cost > self.daily_soft_cap:
                return False, "daily_80pct_budget_reached"

        if wait_needed > 0:
            self._sleep(wait_needed)

        with self._lock:
            self._rollover_if_needed_locked()
            if self.credits_today + cost > self.daily_soft_cap:
                return False, "daily_80pct_budget_reached"
            now_m = self._mono()
            while self._minute_calls and (now_m - self._minute_calls[0]) >= 60.0:
                self._minute_calls.popleft()
            self.credits_today += cost
            if endpoint == "/price":
                self.price_calls_today += 1
                self._last_price_poll_ts = self._clock()
            self.last_call_mono = now_m
            self._minute_calls.append(now_m)
            self._save_locked()
            return True, "ok"

    def mark_interval_fetched(self, interval: str, closed_bar_ts: int) -> None:
        with self._lock:
            self._last_interval_fetch[canonical_interval(interval)] = int(closed_bar_ts)
            self._save_locked()

    def last_fetched_bar(self, interval: str) -> int:
        with self._lock:
            return int(self._last_interval_fetch.get(canonical_interval(interval), 0))

    def can_poll_price(self, min_poll_sec: int = 120) -> bool:
        with self._lock:
            self._rollover_if_needed_locked()
            if self.price_calls_today >= self.daily_price_cap:
                return False
            return (self._clock() - self._last_price_poll_ts) >= float(min_poll_sec)


class TwelveDataClient:
    """
    Read-only Twelve Data API client with local CSV + optional MongoDB candle caching.
    """

    def __init__(
        self,
        cfg: Optional[TwelveDataConfig] = None,
        symbol: Optional[str] = None,
        cache_dir: Optional[str] = None,
        budget: Optional[CreditBudgetTracker] = None,
        session: Optional[requests.Session] = None,
        clock_fn: Callable[[], float] = time.time,
        sleep_fn: Callable[[float], None] = time.sleep,
    ):
        self.cfg = cfg or config.twelvedata
        self.symbol = symbol or config.instrument.symbol
        self.cache_dir = Path(cache_dir or config.candle_cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.budget = budget or CreditBudgetTracker(
            daily_limit=self.cfg.daily_credit_limit,
            minute_limit=self.cfg.minute_credit_limit,
            daily_budget_pct=self.cfg.daily_budget_pct,
            min_call_interval_sec=self.cfg.min_call_interval_sec,
            daily_price_cap=self.cfg.daily_price_call_cap,
            state_file=config.state_file,
            clock_fn=clock_fn,
            sleep_fn=sleep_fn,
        )
        self.session = session or requests.Session()
        self.session.headers.update({"User-Agent": "VinithEURUSDForexBot/1.0", "Accept": "application/json"})
        self._clock = clock_fn
        self._sleep = sleep_fn
        self._memory_candles: Dict[str, pd.DataFrame] = {}

    def _cache_file(self, interval: str) -> Path:
        safe_sym = self.symbol.replace("/", "")
        canon = canonical_interval(interval)
        return self.cache_dir / f"{safe_sym}_{canon}.csv"

    def load_cached_candles(self, interval: str) -> pd.DataFrame:
        canon = canonical_interval(interval)
        if canon in self._memory_candles and not self._memory_candles[canon].empty:
            return self._memory_candles[canon].copy()

        path = self._cache_file(canon)
        if not path.exists():
            return pd.DataFrame(columns=["datetime", "time", "open", "high", "low", "close", "volume"])
        try:
            df = pd.read_csv(path)
            if df.empty or "time" not in df.columns:
                return pd.DataFrame(columns=["datetime", "time", "open", "high", "low", "close", "volume"])
            df["time"] = df["time"].astype(int)
            for col in ("open", "high", "low", "close"):
                df[col] = df[col].astype(float)
            if "volume" not in df.columns:
                df["volume"] = 0.0
            else:
                df["volume"] = df["volume"].fillna(0.0).astype(float)
            df = df.sort_values("time").drop_duplicates("time").reset_index(drop=True)
            self._memory_candles[canon] = df
            return df.copy()
        except Exception as exc:
            log.warning("Failed to read cached candles %s: %s", path, exc)
            return pd.DataFrame(columns=["datetime", "time", "open", "high", "low", "close", "volume"])

    def save_cached_candles(self, interval: str, df: pd.DataFrame) -> None:
        if df is None or df.empty:
            return
        canon = canonical_interval(interval)
        merged = self.load_cached_candles(canon)
        if not merged.empty:
            combined = pd.concat([merged, df], ignore_index=True)
        else:
            combined = df.copy()
        combined["time"] = combined["time"].astype(int)
        combined = combined.sort_values("time").drop_duplicates("time", keep="last").reset_index(drop=True)
        # Keep up to 1500 latest candles in local cache
        if len(combined) > 1500:
            combined = combined.iloc[-1500:].reset_index(drop=True)
        self._memory_candles[canon] = combined
        try:
            path = self._cache_file(canon)
            tmp = path.with_suffix(".tmp")
            combined.to_csv(tmp, index=False)
            tmp.replace(path)
        except Exception as exc:
            log.warning("Failed to write candle cache %s: %s", canon, exc)

    def _request_json(self, endpoint: str, params: Dict[str, Any]) -> Dict[str, Any]:
        if not self.cfg.api_key:
            raise TwelveDataError("TWELVEDATA_API_KEY is not configured in environment (.env)")

        allowed, reason = self.budget.acquire(endpoint, cost=1)
        if not allowed:
            raise TwelveDataError(f"Credit budget blocked {endpoint}: {reason}", is_rate_limit=True)

        url = f"{self.cfg.base_url}{endpoint}"
        query = dict(params)
        query["apikey"] = self.cfg.api_key

        max_retries = 3
        backoff = 2.0
        for attempt in range(max_retries):
            try:
                resp = self.session.get(url, params=query, timeout=self.cfg.request_timeout_sec)
            except requests.exceptions.Timeout as exc:
                log.warning("Twelve Data timeout on %s (attempt %d/%d): %s", endpoint, attempt + 1, max_retries, exc)
                if attempt + 1 < max_retries:
                    self._sleep(backoff)
                    backoff *= 2
                    continue
                raise TwelveDataError(f"Network timeout calling {endpoint}: {exc}") from exc
            except requests.exceptions.RequestException as exc:
                log.warning("Twelve Data network error on %s: %s", endpoint, exc)
                if attempt + 1 < max_retries:
                    self._sleep(backoff)
                    backoff *= 2
                    continue
                raise TwelveDataError(f"Network error calling {endpoint}: {exc}") from exc

            if resp.status_code == 429:
                log.warning("Twelve Data HTTP 429 rate limit on %s; backing off %.1fs", endpoint, backoff)
                if attempt + 1 < max_retries:
                    self._sleep(backoff)
                    backoff *= 2
                    continue
                raise TwelveDataError("Twelve Data HTTP 429 rate limit", code=429, is_rate_limit=True)

            if resp.status_code >= 400:
                raise TwelveDataError(f"Twelve Data HTTP {resp.status_code}: {resp.text[:200]}", code=resp.status_code)

            try:
                data = resp.json()
            except ValueError as exc:
                raise TwelveDataError(f"Invalid JSON from Twelve Data {endpoint}: {exc}") from exc

            if not isinstance(data, dict):
                raise TwelveDataError(f"Unexpected Twelve Data payload type on {endpoint}")

            if data.get("status") == "error":
                code = data.get("code")
                msg = str(data.get("message") or "Unknown Twelve Data error")
                is_rl = code == 429 or "credit" in msg.lower() or "rate" in msg.lower()
                if is_rl and attempt + 1 < max_retries:
                    log.warning("Twelve Data API rate limit error (%s); backing off %.1fs", msg, backoff)
                    self._sleep(backoff)
                    backoff *= 2
                    continue
                raise TwelveDataError(f"Twelve Data error ({code}): {msg}", code=code, is_rate_limit=is_rl)

            return data

        raise TwelveDataError(f"Failed Twelve Data request on {endpoint} after retries")

    def latest_expected_closed_bar_open_ts(self, interval: str, now_ts: Optional[float] = None) -> int:
        """
        Return the open timestamp of the latest CLOSED candle for `interval` given `now_ts`.
        A candle opened at `k * secs` closes at `(k + 1) * secs`.
        With buffer `candle_close_buffer_sec`, it is safe to fetch once `now_ts >= close_ts + buffer`.
        """
        secs = interval_to_seconds(interval)
        ref = int(now_ts if now_ts is not None else self._clock()) - int(self.cfg.candle_close_buffer_sec)
        if ref < secs:
            return 0
        current_open = (ref // secs) * secs
        return current_open - secs

    def is_interval_due(self, interval: str, now_ts: Optional[float] = None) -> bool:
        """
        Return True if a newer closed candle should exist than what we have cached/fetched.
        """
        canon = canonical_interval(interval)
        expected_open = self.latest_expected_closed_bar_open_ts(canon, now_ts=now_ts)
        if expected_open <= 0:
            return False

        cached = self.load_cached_candles(canon)
        if not cached.empty:
            last_cached_open = int(cached["time"].iloc[-1])
            if last_cached_open >= expected_open:
                return False

        last_fetched = self.budget.last_fetched_bar(canon)
        return expected_open > last_fetched

    def get_candles(
        self,
        interval: str = "15min",
        outputsize: Optional[int] = None,
        force_refresh: bool = False,
    ) -> pd.DataFrame:
        """
        Return closed OHLC candles for EUR/USD.
        Uses cached candles whenever the latest closed bar is already present (or market is closed),
        so restarts and non-boundary ticks consume 0 credits.
        """
        canon = canonical_interval(interval)
        now_ts = self._clock()
        now_dt = datetime.fromtimestamp(now_ts, tz=timezone.utc)
        cached = self.load_cached_candles(canon)

        market_open, market_reason = is_forex_market_open(now_dt, self.cfg)
        if not market_open and not force_refresh:
            log.debug("Forex market closed (%s); serving %d cached %s candles.", market_reason, len(cached), canon)
            return cached

        expected_open = self.latest_expected_closed_bar_open_ts(canon, now_ts=now_ts)
        if not force_refresh and not cached.empty:
            last_cached_open = int(cached["time"].iloc[-1])
            if last_cached_open >= expected_open:
                return cached

        # If we already have substantial history (> 100 bars), request a smaller delta window if desired;
        # note Twelve Data /time_series is 1 credit per call regardless of outputsize, so 300 keeps gaps healed.
        req_size = int(outputsize or self.cfg.outputsize)
        try:
            payload = self._request_json(
                "/time_series",
                {
                    "symbol": self.symbol,
                    "interval": canon,
                    "outputsize": req_size,
                    "timezone": self.cfg.timezone,
                },
            )
        except TwelveDataError as exc:
            log.warning("Twelve Data /time_series(%s) skipped/failed: %s", canon, exc)
            return cached

        values = payload.get("values") or []
        if not isinstance(values, list) or len(values) == 0:
            log.warning("Twelve Data returned empty values for %s %s", self.symbol, canon)
            return cached

        rows: List[Dict[str, Any]] = []
        for item in values:
            try:
                dt_str = str(item["datetime"])
                t_sec = parse_twelvedata_datetime(dt_str)
                rows.append(
                    {
                        "datetime": dt_str,
                        "time": t_sec,
                        "open": float(item["open"]),
                        "high": float(item["high"]),
                        "low": float(item["low"]),
                        "close": float(item["close"]),
                        "volume": float(item.get("volume") or 0.0),
                    }
                )
            except Exception:
                continue

        if not rows:
            log.warning("No parseable candles in Twelve Data response for %s %s", self.symbol, canon)
            return cached

        df_new = pd.DataFrame(rows).sort_values("time").drop_duplicates("time").reset_index(drop=True)
        # Drop any forming candle strictly using UTC comparison
        df_closed = drop_forming_candle(df_new, canon, now_ts=self._clock())
        if df_closed.empty:
            return cached

        self.save_cached_candles(canon, df_closed)
        self.budget.mark_interval_fetched(canon, int(df_closed["time"].iloc[-1]))
        return self.load_cached_candles(canon)

    def get_latest_price(self) -> Optional[float]:
        """
        Fetch latest spot price via GET /price?symbol=EUR/USD.
        Intended to be called ONLY while a signal is active/pending (every >= 2 min).
        """
        now_dt = datetime.fromtimestamp(self._clock(), tz=timezone.utc)
        market_open, _ = is_forex_market_open(now_dt, self.cfg)
        if not market_open:
            return None

        if not self.budget.can_poll_price(self.cfg.active_price_poll_sec):
            return None

        try:
            payload = self._request_json("/price", {"symbol": self.symbol})
            raw_price = payload.get("price")
            if raw_price is None:
                return None
            return round(float(raw_price), config.instrument.price_decimals)
        except TwelveDataError as exc:
            log.warning("Twelve Data /price error: %s", exc)
            return None
