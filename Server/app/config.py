"""
Central configuration for EUR/USD Signal-Only Forex Engine (Phase 1).
Loads defaults from Server/config.yaml and overrides from environment variables (.env).
Phase 1 Safety: EXECUTION_ENABLED is hard-enforced to False in code.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import logging
import os
from pathlib import Path
from typing import Any, Dict, List
import yaml

log = logging.getLogger("config")

_SERVER_DIR = Path(__file__).resolve().parent.parent

# Auto-load .env next to Server/ or parent
try:
    from dotenv import load_dotenv
    load_dotenv(_SERVER_DIR / ".env")
    load_dotenv(_SERVER_DIR.parent / ".env")
except Exception:
    pass


def _load_yaml_config(path: Path) -> Dict[str, Any]:
    if not path.exists():
        return {}
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception as exc:
        log.warning("Could not parse %s: %s", path, exc)
        return {}


_YAML_DATA: Dict[str, Any] = _load_yaml_config(
    Path(os.getenv("CONFIG_YAML_PATH", str(_SERVER_DIR / "config.yaml")))
)


def _f(env_name: str, default: float) -> float:
    val = os.getenv(env_name)
    return float(val) if val not in (None, "") else float(default)


def _i(env_name: str, default: int) -> int:
    val = os.getenv(env_name)
    return int(val) if val not in (None, "") else int(default)


def _b(env_name: str, default: bool) -> bool:
    val = os.getenv(env_name)
    if val is None or val == "":
        return bool(default)
    return val.strip().lower() in ("1", "true", "yes", "on")


def _s(env_name: str, default: str) -> str:
    val = os.getenv(env_name)
    return val.strip() if val not in (None, "") else str(default)


def _env_first(*names: str, default: str = "") -> str:
    for n in names:
        v = os.getenv(n)
        if v not in (None, ""):
            return v
    return default


@dataclass
class InstrumentConfig:
    symbol: str = "EUR/USD"
    display_symbol: str = "EURUSD"
    pip_size: float = 0.0001
    price_decimals: int = 5
    spread_pips: float = 1.0
    slippage_pips: float = 0.2
    pip_value_per_lot_usd: float = 10.0

    @classmethod
    def from_yaml(cls, y: Dict[str, Any]) -> "InstrumentConfig":
        inst = y.get("instrument") or {}
        return cls(
            symbol=_s("TRADING_SYMBOL", inst.get("symbol", "EUR/USD")),
            display_symbol=_s("DISPLAY_SYMBOL", inst.get("display_symbol", "EURUSD")),
            pip_size=float(inst.get("pip_size", 0.0001)),
            price_decimals=int(inst.get("price_decimals", 5)),
            spread_pips=_f("SPREAD_PIPS", inst.get("spread_pips", 1.0)),
            slippage_pips=_f("SLIPPAGE_PIPS", inst.get("slippage_pips", 0.2)),
            pip_value_per_lot_usd=float(inst.get("pip_value_per_lot_usd", 10.0)),
        )


@dataclass
class TwelveDataConfig:
    api_key: str = ""
    base_url: str = "https://api.twelvedata.com"
    timezone: str = "UTC"
    outputsize: int = 300
    request_timeout_sec: int = 12
    daily_credit_limit: int = 800
    minute_credit_limit: int = 8
    daily_budget_pct: float = 0.80
    min_call_interval_sec: float = 8.0
    active_price_poll_sec: int = 120
    daily_price_call_cap: int = 300
    candle_close_buffer_sec: int = 10
    intervals: List[str] = field(default_factory=lambda: ["15min", "1h", "4h", "1day"])
    skip_weekend_closure: bool = True
    friday_close_utc: str = "22:00"
    sunday_open_utc: str = "22:00"
    holidays_utc: List[str] = field(default_factory=list)

    @classmethod
    def from_yaml(cls, y: Dict[str, Any]) -> "TwelveDataConfig":
        td = y.get("twelvedata") or {}
        mh = td.get("market_hours") or {}
        return cls(
            api_key=os.getenv("TWELVEDATA_API_KEY", "").strip(),
            base_url=_s("TWELVEDATA_BASE_URL", td.get("base_url", "https://api.twelvedata.com")).rstrip("/"),
            timezone=str(td.get("timezone", "UTC")),
            outputsize=int(td.get("outputsize", 300)),
            request_timeout_sec=int(td.get("request_timeout_sec", 12)),
            daily_credit_limit=_i("TWELVEDATA_DAILY_LIMIT", td.get("daily_credit_limit", 800)),
            minute_credit_limit=_i("TWELVEDATA_MINUTE_LIMIT", td.get("minute_credit_limit", 8)),
            daily_budget_pct=float(td.get("daily_budget_pct", 0.80)),
            min_call_interval_sec=float(td.get("min_call_interval_sec", 8.0)),
            active_price_poll_sec=int(td.get("active_price_poll_sec", 120)),
            daily_price_call_cap=int(td.get("daily_price_call_cap", 300)),
            candle_close_buffer_sec=int(td.get("candle_close_buffer_sec", 10)),
            intervals=list(td.get("intervals", ["15min", "1h", "4h", "1day"])),
            skip_weekend_closure=bool(mh.get("skip_weekend_closure", True)),
            friday_close_utc=str(mh.get("friday_close_utc", "22:00")),
            sunday_open_utc=str(mh.get("sunday_open_utc", "22:00")),
            holidays_utc=list(mh.get("holidays_utc") or []),
        )


@dataclass
class RiskConfig:
    account_balance_usd: float = 6000.0
    default_risk_pct: float = 1.0
    reduced_risk_pct: float = 0.5
    min_rr_ratio: float = 1.5
    preferred_rr_ratio: float = 2.0
    tp1_fraction: float = 0.5

    @property
    def risk_per_trade_pct(self) -> float:
        return self.default_risk_pct / 100.0

    @classmethod
    def from_yaml(cls, y: Dict[str, Any]) -> "RiskConfig":
        r = y.get("risk") or {}
        return cls(
            account_balance_usd=_f("ACCOUNT_BALANCE_USD", r.get("account_balance_usd", 6000.0)),
            default_risk_pct=_f("RISK_PER_TRADE_PCT", r.get("default_risk_pct", 1.0)),
            reduced_risk_pct=_f("REDUCED_RISK_PCT", r.get("reduced_risk_pct", 0.5)),
            min_rr_ratio=_f("MIN_RR_RATIO", r.get("min_rr_ratio", 1.5)),
            preferred_rr_ratio=_f("PREFERRED_RR_RATIO", r.get("preferred_rr_ratio", 2.0)),
            tp1_fraction=_f("TP1_FRACTION", r.get("tp1_fraction", 0.5)),
        )


@dataclass
class LondonBreakoutConfig:
    enabled: bool = True
    timeframe: str = "15min"
    timezone: str = "Europe/London"
    box_mode: str = "asian"
    asian_start_utc: str = "00:00"
    asian_end_utc: str = "07:00"
    pre_open_start_london: str = "05:00"
    pre_open_end_london: str = "08:00"
    trade_start_london: str = "08:00"
    trade_end_london: str = "11:00"
    breakout_buffer_pips: float = 2.0
    min_range_pips: float = 12.0
    max_range_pips: float = 45.0
    sl_mode: str = "opposite"
    tp1_range_mult: float = 1.0
    tp2_range_mult: float = 2.0
    retest_mode: bool = False
    max_trades_per_day: int = 1


@dataclass
class EmaPullbackConfig:
    enabled: bool = True
    timeframe: str = "15min"
    htf_timeframe: str = "1h"
    ema_fast: int = 9
    ema_slow: int = 21
    htf_ema_fast: int = 50
    htf_ema_slow: int = 200
    pullback_tolerance_pips: float = 3.0
    sl_atr_buffer: float = 0.25
    tp_rr: float = 2.0
    min_htf_ema_sep_pips: float = 5.0
    min_htf_slope_pips: float = 1.5
    max_ema21_crosses_20: int = 3


@dataclass
class RsiBbReversionConfig:
    enabled: bool = True
    timeframe: str = "15min"
    max_adx: float = 20.0
    rsi_period: int = 14
    rsi_oversold: float = 30.0
    rsi_overbought: float = 70.0
    bb_period: int = 20
    bb_std: float = 2.0
    sl_atr_buffer: float = 0.25
    allow_counter_trend: bool = True


@dataclass
class PivotRoundConfig:
    enabled: bool = True
    timeframe: str = "15min"
    round_step_pips: float = 50.0
    touch_tolerance_pips: float = 3.0
    min_wick_body_ratio: float = 0.5
    london_open_mode: bool = True
    break_retest_mode: bool = True
    sl_pips_buffer: float = 4.0


@dataclass
class MacdEmaConfig:
    enabled: bool = True
    timeframe: str = "1h"
    fast_period: int = 12
    slow_period: int = 26
    signal_period: int = 9
    ema_trend_period: int = 50
    sl_atr_mult: float = 1.5
    tp_rr: float = 2.0


@dataclass
class SmcConfig:
    enabled: bool = True
    timeframe: str = "15min"
    swing_length: int = 5
    equal_level_tol_pips: float = 2.0
    sweep_lookback_bars: int = 16
    sl_buffer_pips: float = 1.0
    min_rr_ratio: float = 2.0
    preferred_rr_ratio: float = 3.0
    sessions_only: bool = True


@dataclass
class HarmonicsConfig:
    enabled: bool = False
    timeframe: str = "15min"
    swing_length: int = 5
    ratio_tolerance: float = 0.06
    patterns: List[str] = field(default_factory=lambda: ["Gartley", "Bat", "Butterfly", "Crab", "Cypher"])


@dataclass
class StrategyConfig:
    symbol: str = "EUR/USD"
    timeframe: str = "15min"
    london_start_utc: str = "07:00"
    london_end_utc: str = "16:00"
    ny_start_utc: str = "12:00"
    ny_end_utc: str = "21:00"
    overlap_start_utc: str = "12:00"
    overlap_end_utc: str = "16:00"
    enforce_htf_bias: bool = True
    allow_counter_trend_mean_reversion: bool = True
    min_confluence_score: int = 60
    high_conviction_score: int = 80
    max_signals_per_day: int = 2
    max_active_signals: int = 1
    stop_after_consecutive_sl: int = 2
    signal_expiry_candles: int = 8
    signal_cooldown_candles: int = 2
    daily_summary_utc: str = "21:00"
    news_blackout_minutes: int = 30
    news_blackout_events: List[Dict[str, str]] = field(default_factory=list)
    london_breakout: LondonBreakoutConfig = field(default_factory=LondonBreakoutConfig)
    ema_pullback: EmaPullbackConfig = field(default_factory=EmaPullbackConfig)
    rsi_bb_reversion: RsiBbReversionConfig = field(default_factory=RsiBbReversionConfig)
    pivot_round: PivotRoundConfig = field(default_factory=PivotRoundConfig)
    macd_ema: MacdEmaConfig = field(default_factory=MacdEmaConfig)
    smc: SmcConfig = field(default_factory=SmcConfig)
    harmonics: HarmonicsConfig = field(default_factory=HarmonicsConfig)

    @classmethod
    def from_yaml(cls, y: Dict[str, Any]) -> "StrategyConfig":
        g = y.get("global_rules") or {}
        s = y.get("strategies") or {}
        inst = y.get("instrument") or {}
        ldn = g.get("london_session_utc") or {}
        ny = g.get("ny_session_utc") or {}
        ov = g.get("overlap_session_utc") or {}

        def _build(dc_cls, key: str):
            raw = dict(s.get(key) or {})
            valid_fields = {f for f in dc_cls.__dataclass_fields__}
            return dc_cls(**{k: v for k, v in raw.items() if k in valid_fields})

        return cls(
            symbol=_s("TRADING_SYMBOL", inst.get("symbol", "EUR/USD")),
            timeframe=_s("SIGNAL_TIMEFRAME", g.get("primary_timeframe", "15min")),
            london_start_utc=str(ldn.get("start", "07:00")),
            london_end_utc=str(ldn.get("end", "16:00")),
            ny_start_utc=str(ny.get("start", "12:00")),
            ny_end_utc=str(ny.get("end", "21:00")),
            overlap_start_utc=str(ov.get("start", "12:00")),
            overlap_end_utc=str(ov.get("end", "16:00")),
            enforce_htf_bias=bool(g.get("enforce_htf_bias", True)),
            allow_counter_trend_mean_reversion=bool(g.get("allow_counter_trend_mean_reversion", True)),
            min_confluence_score=int(g.get("min_confluence_score", 60)),
            high_conviction_score=int(g.get("high_conviction_score", 80)),
            max_signals_per_day=int(g.get("max_signals_per_day", 2)),
            max_active_signals=int(g.get("max_active_signals", 1)),
            stop_after_consecutive_sl=int(g.get("stop_after_consecutive_sl", 2)),
            signal_expiry_candles=int(g.get("signal_expiry_candles", 8)),
            signal_cooldown_candles=int(g.get("signal_cooldown_candles", 2)),
            daily_summary_utc=str(g.get("daily_summary_utc", "21:00")),
            news_blackout_minutes=int(g.get("news_blackout_minutes", 30)),
            news_blackout_events=list(g.get("news_blackout_events") or []),
            london_breakout=_build(LondonBreakoutConfig, "london_breakout"),
            ema_pullback=_build(EmaPullbackConfig, "ema_pullback"),
            rsi_bb_reversion=_build(RsiBbReversionConfig, "rsi_bb_reversion"),
            pivot_round=_build(PivotRoundConfig, "pivot_round"),
            macd_ema=_build(MacdEmaConfig, "macd_ema"),
            smc=_build(SmcConfig, "smc"),
            harmonics=_build(HarmonicsConfig, "harmonics"),
        )


@dataclass
class TelegramConfig:
    bot_token: str = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id: str = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    subscribers_file: str = os.getenv(
        "TELEGRAM_SUBSCRIBERS_FILE",
        str(_SERVER_DIR / "data" / "eurusd_telegram_subscribers.json"),
    )


@dataclass
class StatsConfig:
    beta_prior_alpha: float = _f("STATS_BETA_PRIOR_ALPHA", 2.0)
    beta_prior_beta: float = _f("STATS_BETA_PRIOR_BETA", 3.0)
    shrinkage_strength: float = _f("STATS_SHRINKAGE_STRENGTH", 10.0)
    payoff_shrinkage_strength: float = _f("STATS_PAYOFF_SHRINKAGE_STRENGTH", 5.0)
    min_bucket_n: int = _i("STATS_MIN_BUCKET_N", 30)
    be_tolerance_r: float = _f("STATS_BE_TOLERANCE_R", 0.02)
    bucket_stats_file: str = os.getenv(
        "BUCKET_STATS_FILE",
        str(_SERVER_DIR / "data" / "eurusd_bucket_stats.json"),
    )


@dataclass
class AppConfig:
    instrument: InstrumentConfig = field(default_factory=lambda: InstrumentConfig.from_yaml(_YAML_DATA))
    twelvedata: TwelveDataConfig = field(default_factory=lambda: TwelveDataConfig.from_yaml(_YAML_DATA))
    risk: RiskConfig = field(default_factory=lambda: RiskConfig.from_yaml(_YAML_DATA))
    strategy: StrategyConfig = field(default_factory=lambda: StrategyConfig.from_yaml(_YAML_DATA))
    telegram: TelegramConfig = field(default_factory=TelegramConfig)
    stats: StatsConfig = field(default_factory=StatsConfig)
    api_port: int = int(_env_first("PYTHON_ENGINE_PORT", "PORT", default="8000"))
    execution_enabled: bool = False  # Hard-enforced False in Phase 1
    paper_mode: bool = _b("PAPER_MODE", True)
    mongodb_uri: str = os.getenv("MONGODB_URI", "mongodb://localhost:27017")
    mongodb_db_name: str = os.getenv("MONGODB_DB_NAME", "complete_trade_auto")
    mongodb_candles_collection: str = os.getenv("MONGODB_EURUSD_CANDLES_COLLECTION", "eurusd_candles")
    mongodb_signals_collection: str = os.getenv("MONGODB_EURUSD_SIGNALS_COLLECTION", "eurusd_signals")
    mongodb_stats_collection: str = os.getenv("MONGODB_EURUSD_STATS_COLLECTION", "eurusd_stats")
    mongodb_state_collection: str = os.getenv("MONGODB_EURUSD_STATE_COLLECTION", "eurusd_state")
    mongodb_subscribers_collection: str = os.getenv("MONGODB_EURUSD_SUBSCRIBERS_COLLECTION", "eurusd_telegram_subscribers")
    signals_log_file: str = os.getenv(
        "SIGNALS_LOG_FILE",
        str(_SERVER_DIR / "data" / "eurusd_signals.json"),
    )
    state_file: str = os.getenv(
        "STATE_FILE",
        str(_SERVER_DIR / "data" / "eurusd_state.json"),
    )
    candle_cache_dir: str = os.getenv(
        "CANDLE_CACHE_DIR",
        str(_SERVER_DIR / "data" / "candles" / "eurusd"),
    )

    def __post_init__(self):
        if os.getenv("EXECUTION_ENABLED", "false").strip().lower() in ("1", "true", "yes", "on"):
            log.warning("EXECUTION_ENABLED=true was requested in env, but Phase 1 hard-locks EXECUTION_ENABLED=false.")
        self.execution_enabled = False


config = AppConfig()
