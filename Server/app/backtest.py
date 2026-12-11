"""
Zero-Lookahead EUR/USD Backtester for Phase 1 Signal-Only Engine.
Replays historical/cached candles through the exact EurUsdSignalEngine pipeline
(strategies -> global rules -> confluence score -> lifecycle), reporting overall
and per-strategy win rate, average R, profit factor, max drawdown, and pips.

CLI Usage (from Server/):
    python -m app.backtest --days 90 --spread 1.0 --slippage 0.2
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from dataclasses import replace
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import tempfile
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from app.config import AppConfig, config as default_config
from app.indicators.core import PIP_SIZE
from app.signal_engine import EurUsdSignalEngine
from app.signal_logger import SignalLogger
from app.stats.bucket_stats import BucketStatsTracker
from app.telegram import TelegramNotifier
from app.twelvedata_client import TwelveDataClient

log = logging.getLogger("backtest")

_SERVER_DIR = Path(__file__).resolve().parent.parent
DEFAULT_RESULTS_PATH = _SERVER_DIR / "data" / "eurusd_backtest_results.json"


def _compute_bucket_metrics(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    resolved = [s for s in rows if str(s.get("status", "")).lower() in ("tp1", "tp2", "sl")]
    expired = [s for s in rows if str(s.get("status", "")).lower() in ("expired", "invalidated")]
    wins = [s for s in resolved if float(s.get("realized_r") or 0.0) > 0]
    losses = [s for s in resolved if float(s.get("realized_r") or 0.0) <= 0]

    r_vals = [float(s.get("realized_r") or 0.0) for s in resolved]
    pips_vals = [float(s.get("realized_pips") or 0.0) for s in resolved]
    net_r = sum(r_vals)
    total_pips = sum(pips_vals)
    avg_r = (net_r / len(resolved)) if resolved else 0.0
    gross_win_r = sum(r for r in r_vals if r > 0)
    gross_loss_r = abs(sum(r for r in r_vals if r <= 0))
    pf: Any = round(gross_win_r / gross_loss_r, 2) if gross_loss_r > 0 else (round(gross_win_r, 2) if gross_win_r > 0 else 0.0)
    win_rate = (len(wins) / len(resolved) * 100.0) if resolved else 0.0

    # Max drawdown in R
    cum_r = 0.0
    peak_r = 0.0
    max_dd_r = 0.0
    for r in r_vals:
        cum_r += r
        if cum_r > peak_r:
            peak_r = cum_r
        max_dd_r = max(max_dd_r, peak_r - cum_r)

    return {
        "signals": len(rows),
        "resolved": len(resolved),
        "expired_or_invalidated": len(expired),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate_pct": round(win_rate, 2),
        "avg_r": round(avg_r, 4),
        "net_r": round(net_r, 4),
        "total_pips": round(total_pips, 1),
        "profit_factor": pf,
        "max_drawdown_r": round(max_dd_r, 4),
    }


def _breakdown_by(signals: List[Dict[str, Any]], key_fn: Callable[[Dict[str, Any]], str]) -> Dict[str, Any]:
    grouped: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for s in signals:
        grouped[key_fn(s)].append(s)
    return {k: _compute_bucket_metrics(v) for k, v in sorted(grouped.items())}


def _resample_candles(df_15m: pd.DataFrame, period_secs: int) -> pd.DataFrame:
    if df_15m is None or df_15m.empty or "time" not in df_15m.columns:
        return pd.DataFrame()
    df = df_15m.copy()
    df["_bucket"] = (df["time"].astype(np.int64) // period_secs) * period_secs
    agg_map = {"open": "first", "high": "max", "low": "min", "close": "last"}
    if "volume" in df.columns:
        agg_map["volume"] = "sum"
    out = df.groupby("_bucket", sort=True).agg(agg_map).reset_index().rename(columns={"_bucket": "time"})
    return out


class _NullNotifier(TelegramNotifier):
    def __init__(self, tmp_dir: Path):
        super().__init__(
            min_interval_seconds=0.0,
            subscribers_file=str(tmp_dir / "subs.json"),
            state_file=str(tmp_dir / "state.json"),
        )

    def send_message(self, text: str, timeout: float = 10.0) -> Tuple[bool, str]:
        return True, "backtest_suppressed"


class EurUsdBacktester:
    """
    Zero-lookahead historical replayer using EurUsdSignalEngine.
    """

    def __init__(
        self,
        df_15m: pd.DataFrame,
        df_1h: Optional[pd.DataFrame] = None,
        df_4h: Optional[pd.DataFrame] = None,
        df_1d: Optional[pd.DataFrame] = None,
        initial_equity: float = 6000.0,
        spread_pips: Optional[float] = None,
        slippage_pips: Optional[float] = None,
        cfg: Optional[AppConfig] = None,
        only_strategy: Optional[str] = None,
    ):
        base_cfg = cfg or default_config
        inst_cfg = replace(
            base_cfg.instrument,
            spread_pips=base_cfg.instrument.spread_pips if spread_pips is None else float(spread_pips),
            slippage_pips=base_cfg.instrument.slippage_pips if slippage_pips is None else float(slippage_pips),
        )
        risk_cfg = replace(base_cfg.risk, account_balance_usd=float(initial_equity))

        strat_cfg = base_cfg.strategy
        if only_strategy:
            key = only_strategy.strip().lower()
            strat_cfg = replace(
                base_cfg.strategy,
                london_breakout=replace(base_cfg.strategy.london_breakout, enabled=("london" in key)),
                ema_pullback=replace(base_cfg.strategy.ema_pullback, enabled=("ema" in key)),
                rsi_bb_reversion=replace(base_cfg.strategy.rsi_bb_reversion, enabled=("rsi" in key or "bb" in key)),
                pivot_round=replace(base_cfg.strategy.pivot_round, enabled=("pivot" in key or "round" in key)),
                macd_ema=replace(base_cfg.strategy.macd_ema, enabled=("macd" in key)),
                smc=replace(base_cfg.strategy.smc, enabled=("smc" in key or "ict" in key)),
                harmonics=replace(base_cfg.strategy.harmonics, enabled=("harmonic" in key)),
            )

        self.cfg = replace(base_cfg, instrument=inst_cfg, risk=risk_cfg, strategy=strat_cfg)
        self.df_15m = df_15m.sort_values("time").reset_index(drop=True) if "time" in df_15m.columns else df_15m.copy().reset_index(drop=True)
        self.df_1h = df_1h.sort_values("time").reset_index(drop=True) if (df_1h is not None and not df_1h.empty) else _resample_candles(self.df_15m, 3600)
        self.df_4h = df_4h.sort_values("time").reset_index(drop=True) if (df_4h is not None and not df_4h.empty) else _resample_candles(self.df_15m, 14400)
        self.df_1d = df_1d.sort_values("time").reset_index(drop=True) if (df_1d is not None and not df_1d.empty) else _resample_candles(self.df_15m, 86400)
        self.initial_equity = float(initial_equity)

    def run(self, warmup: Optional[int] = None) -> Dict[str, Any]:
        n = len(self.df_15m)
        if n < 60:
            return {"error": "Insufficient 15min candles (need >= 60)", "cycles_evaluated": 0, "total_trades": 0}

        has_time = "time" in self.df_15m.columns
        times_15m = self.df_15m["time"].to_numpy(dtype=np.int64) if has_time else np.arange(n, dtype=np.int64) * 900
        times_1h = self.df_1h["time"].to_numpy(dtype=np.int64) if (not self.df_1h.empty and "time" in self.df_1h.columns) else None
        times_4h = self.df_4h["time"].to_numpy(dtype=np.int64) if (not self.df_4h.empty and "time" in self.df_4h.columns) else None
        times_1d = self.df_1d["time"].to_numpy(dtype=np.int64) if (not self.df_1d.empty and "time" in self.df_1d.columns) else None

        start_idx = warmup if warmup is not None else (100 if n > 150 else 50)
        cycles_evaluated = 0
        flat_reasons: Dict[str, int] = defaultdict(int)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            sig_logger = SignalLogger(str(tmp_path / "bt_signals.json"))
            b_stats = BucketStatsTracker(self.cfg.stats, storage_path=tmp_path / "bt_buckets.json", auto_load=False)
            null_notif = _NullNotifier(tmp_path)
            td_client = TwelveDataClient(self.cfg.twelvedata, symbol=self.cfg.instrument.symbol, cache_dir=str(tmp_path / "cache"))
            engine = EurUsdSignalEngine(
                cfg=self.cfg,
                client=td_client,
                logger=sig_logger,
                notifier=null_notif,
                bucket_stats=b_stats,
                state_file=str(tmp_path / "bt_state.json"),
            )

            for i in range(start_idx, n):
                t_i = int(times_15m[i])
                cycles_evaluated += 1
                win_15 = self.df_15m.iloc[max(0, i - 299) : i + 1]

                # Strictly closed HTF slices (bar_open + bar_period <= t_i + 900)
                win_1h = self.df_1h
                if times_1h is not None:
                    idx_1h = int(np.searchsorted(times_1h, t_i - 2700, side="right"))
                    win_1h = self.df_1h.iloc[max(0, idx_1h - 299) : idx_1h]

                win_4h = self.df_4h
                if times_4h is not None:
                    idx_4h = int(np.searchsorted(times_4h, t_i - 13500, side="right"))
                    win_4h = self.df_4h.iloc[max(0, idx_4h - 200) : idx_4h]

                win_1d = self.df_1d
                if times_1d is not None:
                    idx_1d = int(np.searchsorted(times_1d, t_i - 85500, side="right"))
                    win_1d = self.df_1d.iloc[max(0, idx_1d - 60) : idx_1d]

                res = engine.evaluate_dataframes(
                    df_15m=win_15,
                    df_1h=win_1h,
                    df_4h=win_4h,
                    df_1d=win_1d,
                    now_ts=t_i,
                )
                if res.get("action") == "stay_flat" and res.get("reason"):
                    key = str(res["reason"]).split("(")[0].strip()[:60]
                    flat_reasons[key] += 1

            all_signals = list(reversed(sig_logger.list_signals(limit=5000)))

        overall = _compute_bucket_metrics(all_signals)
        resolved = [s for s in all_signals if str(s.get("status", "")).lower() in ("tp1", "tp2", "sl")]

        eq = self.initial_equity
        peak_eq = eq
        max_dd_pct = 0.0
        ui_trades: List[Dict[str, Any]] = []

        for s in resolved:
            r_val = float(s.get("realized_r") or 0.0)
            p_val = float(s.get("realized_pips") or 0.0)
            risk_pct = float(s.get("risk_pct") or self.cfg.risk.default_risk_pct) / 100.0
            trade_pnl = eq * risk_pct * r_val
            eq += trade_pnl
            if eq > peak_eq:
                peak_eq = eq
            if peak_eq > 0:
                max_dd_pct = max(max_dd_pct, (peak_eq - eq) / peak_eq * 100.0)

            ui_trades.append(
                {
                    "entry_time": s.get("entry_touched_ts") or s.get("created_ts"),
                    "exit_time": s.get("closed_ts"),
                    "side": str(s.get("direction", "BUY")).lower(),
                    "strategy": s.get("strategy"),
                    "setup_type": s.get("setup_type"),
                    "session": s.get("session"),
                    "entry_price": s.get("entry"),
                    "exit_price": s.get("closed_price"),
                    "exit_reason": s.get("outcome"),
                    "pips": p_val,
                    "realized_r": r_val,
                    "net_pnl": round(trade_pnl, 2),
                    "return_pct": round(r_val * risk_pct * 100.0, 3),
                }
            )

        net_pnl = eq - self.initial_equity
        breakdowns = {
            "strategy": _breakdown_by(all_signals, lambda s: str(s.get("strategy") or "UNKNOWN")),
            "session": _breakdown_by(all_signals, lambda s: str(s.get("session") or "UNKNOWN")),
            "htf_bias": _breakdown_by(all_signals, lambda s: str(s.get("htf_bias") or "UNKNOWN")),
            "regime": _breakdown_by(all_signals, lambda s: str(s.get("regime") or "UNKNOWN")),
            "hour_of_day": _breakdown_by(
                all_signals,
                lambda s: datetime.fromtimestamp(int(s["created_ts"]), tz=timezone.utc).strftime("%H:00 UTC"),
            ),
        }

        return {
            "symbol": self.cfg.instrument.symbol,
            "timeframe": self.cfg.strategy.timeframe,
            "spread_pips": self.cfg.instrument.spread_pips,
            "slippage_pips": self.cfg.instrument.slippage_pips,
            "cycles_evaluated": cycles_evaluated,
            "total_signals": overall["signals"],
            "total_trades": overall["resolved"],
            "wins": overall["wins"],
            "losses": overall["losses"],
            "expired_or_invalidated": overall["expired_or_invalidated"],
            "win_rate_pct": overall["win_rate_pct"],
            "avg_r": overall["avg_r"],
            "expectancy": overall["avg_r"],
            "profit_factor": overall["profit_factor"],
            "net_r": overall["net_r"],
            "total_pips": overall["total_pips"],
            "max_drawdown_r": overall["max_drawdown_r"],
            "max_drawdown_pct": round(max_dd_pct, 2),
            "initial_equity": self.initial_equity,
            "final_equity": round(eq, 2),
            "net_pnl": round(net_pnl, 2),
            "return_pct": round((net_pnl / self.initial_equity) * 100.0, 2) if self.initial_equity > 0 else 0.0,
            "by_strategy": breakdowns["strategy"],
            "breakdowns": breakdowns,
            "flat_reasons_count": dict(sorted(flat_reasons.items(), key=lambda kv: -kv[1])),
            "signals": all_signals,
            "trades": ui_trades,
        }


Backtester = EurUsdBacktester


def main():
    parser = argparse.ArgumentParser(description="EUR/USD Signal-Only Backtester")
    parser.add_argument("--spread", type=float, default=default_config.instrument.spread_pips, help="Spread in pips")
    parser.add_argument("--slippage", type=float, default=default_config.instrument.slippage_pips, help="Slippage in pips")
    parser.add_argument("--strategy", type=str, default=None, help="Filter to a single strategy name")
    parser.add_argument("--equity", type=float, default=default_config.risk.account_balance_usd, help="Initial reference balance USD")
    args = parser.parse_args()

    td = TwelveDataClient(default_config.twelvedata, symbol=default_config.instrument.symbol)
    df_15m = td.load_cached_candles("15min")
    if df_15m.empty:
        df_15m = td.get_candles("15min")
    df_1h = td.load_cached_candles("1h")
    df_4h = td.load_cached_candles("4h")
    df_1d = td.load_cached_candles("1day")

    if df_15m.empty:
        print("No EUR/USD 15min candles cached or fetched. Set TWELVEDATA_API_KEY or populate Server/data/candles/eurusd/.")
        return

    bt = EurUsdBacktester(
        df_15m=df_15m,
        df_1h=df_1h,
        df_4h=df_4h,
        df_1d=df_1d,
        initial_equity=args.equity,
        spread_pips=args.spread,
        slippage_pips=args.slippage,
        only_strategy=args.strategy,
    )
    res = bt.run()
    DEFAULT_RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    DEFAULT_RESULTS_PATH.write_text(json.dumps(res, indent=2, default=str), encoding="utf-8")
    summary = {k: v for k, v in res.items() if k not in ("signals", "trades", "flat_reasons_count")}
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
