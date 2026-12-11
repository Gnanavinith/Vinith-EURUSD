# EUR/USD Forex Signal Engine (Phase 1 — Signal-Only)

> **Disclaimer:** Educational signals. Not investment advice. Past performance does not guarantee future results.

Phase 1 is **strictly signal-only** (`EXECUTION_ENABLED=false` hard-enforced in code, zero order functions anywhere). You review signals on Telegram and the React dashboard and enter trades manually.

---

## Architecture Overview

- **Backend (`Server/`)**: FastAPI + Python 3, Twelve Data read-only `EUR/USD` market data, local pandas/numpy indicator engine (`app/indicators/`), 6 EUR/USD strategies + Fibonacci confluence + optional harmonics (`app/strategies/`), global rules & 0–100 confluence scorer (`app/signal_engine.py`), Telegram alerts (`app/telegram.py`), MongoDB persistence into separate EUR/USD collections (`eurusd_candles`, `eurusd_signals`, `eurusd_stats`, `eurusd_state`, `eurusd_telegram_subscribers`), and zero-lookahead backtester (`app/backtest.py`).
- **Frontend (`Client/`)**: React + Vite + Tailwind CSS dashboard formatted to 5 decimals (`1.08500`) and pips, with `FX:EURUSD` TradingView chart, signal history ledger, Twelve Data credit-budget KPI, and strategy backtest panel.

---

## Setup & Environment Variables

1. Copy `Server/.env.example` to `Server/.env` and fill in your credentials (never commit `.env` or real keys):
   ```env
   PORT=8000
   EXECUTION_ENABLED=false
   PAPER_MODE=true

   TWELVEDATA_API_KEY=your_twelvedata_api_key
   TRADING_SYMBOL=EUR/USD
   SIGNAL_TIMEFRAME=15min

   ACCOUNT_BALANCE_USD=6000
   RISK_PER_TRADE_PCT=1.0
   SPREAD_PIPS=1.0

   MONGODB_URI=mongodb://localhost:27017
   MONGODB_DB_NAME=complete_trade_auto
   MONGODB_EURUSD_CANDLES_COLLECTION=eurusd_candles
   MONGODB_EURUSD_SIGNALS_COLLECTION=eurusd_signals
   MONGODB_EURUSD_STATS_COLLECTION=eurusd_stats
   MONGODB_EURUSD_STATE_COLLECTION=eurusd_state
   MONGODB_EURUSD_SUBSCRIBERS_COLLECTION=eurusd_telegram_subscribers

   TELEGRAM_BOT_TOKEN=your_telegram_bot_token
   TELEGRAM_CHAT_ID=your_telegram_chat_id
   ```
2. Tune strategy, session, credit-budget, and news blackout parameters in `Server/config.yaml`.

---

## How to Run

### 1. Install Dependencies & Initialize Collections/Indexes
```bash
cd Server
pip install -r requirements.txt
python -m app.init_db
```

### 2. Run the FastAPI Signal Engine
```bash
cd Server
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

### 3. Run the Client Dashboard
```bash
cd Client
npm install
npm run dev
```

### 4. Run Backtests & Unit Tests
```bash
cd Server
python -m pytest -v
python -m app.backtest --spread 1.0 --slippage 0.2
```

---

## Twelve Data Credit-Budget Design (Basic Plan: 8/min, 800/day)

1. **No fixed 1-minute `/time_series` polling**: The scheduler wakes every 30s to check the UTC clock and only calls Twelve Data when a candle boundary has closed (`+10s` buffer):
   - `15min` → ~96 calls/day
   - `1h` → ~24 calls/day
   - `4h` → ~6 calls/day
   - `1day` → ~1 call/day
   - Total scheduled candle calls ≈ **127 credits/day** on trading days.
2. **All indicators computed locally**: `EMA`, `SMA`, `RSI`, `ATR`, `Bollinger Bands`, `MACD`, `ADX/+DI/-DI`, `Daily Pivots`, and `Fibonacci` are computed locally via `pandas`/`numpy`. Twelve Data indicator endpoints are never called.
3. **Closed-candle anti-repaint filter**: Any trailing candle where `datetime + interval > now_utc` is dropped immediately.
4. **8-second call stagger & 8/min guard**: Requests are spaced at least 8 seconds apart so minute bursts stay below the 8 credits/min cap.
5. **Active-signal `/price` polling**: `GET /price?symbol=EUR/USD` is called at most every 2 minutes *only* while a signal is `pending` or `active` (capped at 300/day).
6. **80% daily safety stop**: At 640/800 credits in a UTC day, further API calls are refused until `00:00 UTC`, a warning is logged, and one Telegram alert is sent for the day.
7. **DB + CSV caching & weekend closure**: Closed candles are persisted to `eurusd_candles` and local CSV (`Server/data/candles/eurusd/`) so restarts do not re-fetch history. Market closures (Friday ~22:00 UTC to Sunday ~22:00 UTC and configured UTC holidays) are skipped with 0 API calls.

---

## Default Settings Summary

| Parameter | Default | Location |
|---|---|---|
| Symbol / Pip / Decimals | `EUR/USD` / `0.0001` / `5` | `config.yaml` |
| Spread / Slippage | `1.0` pip / `0.2` pips | `config.yaml` |
| Account Balance / Risk | `$6,000` / `1.0%` (score ≥ 80), `0.5%` (60–79) | `config.yaml` |
| Sessions (UTC) | London `07:00–16:00`, NY `12:00–21:00`, Overlap `12:00–16:00` | `config.yaml` |
| News Blackout | `±30 min` around configured CPI/FOMC/ECB/NFP | `config.yaml` |
| Global Limits | Min R:R `1.5`, Min Confluence `60`, Max `2`/day, Max `1` active, Stop after `2` SL, Expiry `8` bars | `config.yaml` |
| London Breakout | Asian `00:00–07:00 UTC` (or `05:00–08:00 London` pre-open), Trade `08:00–11:00 London`, Range `12–45` pips, Buffer `2` pips | `config.yaml` |
| EMA Pullback | 1h `EMA50/200`, 15m `EMA9/21` + `38.2–61.8%` Fib, Chop filter `≤3` crosses in 20 bars, SL `0.25 ATR` | `config.yaml` |
| RSI + BB Reversion | 15m `ADX < 20`, `RSI(14) < 30 / > 70`, `BB(20, 2σ pop)`, Counter-trend allowed | `config.yaml` |
| Pivots + Round Numbers | Previous day `P/R1-3/S1-3` + `50-pip` round levels (`x.xx00`, `x.xx50`) | `config.yaml` |
| MACD + EMA | 1h `MACD(12,26,9)` cross above/below `0` + `EMA50`, SL `1.5 ATR`, TP `2R` | `config.yaml` |
| SMC / ICT | Swing `5`, Equal H/L `2 pips`, Sweep + `15m CHoCH/BOS` + `FVG/OB`, SL `+1 pip + spread`, Min `1:2` | `config.yaml` |
| Harmonics | `enabled: false` (Gartley/Bat/Butterfly/Crab/Cypher) | `config.yaml` |

---

## Which Strategies to Backtest First

1. **London Range Breakout (`--strategy london`)**: Highest structural clarity on EUR/USD; test `box_mode: "asian"` vs `"pre_open"` and `sl_mode: "opposite"` vs `"mid"` over 90+ days first.
2. **EMA Trend Pullback (`--strategy ema`)**: Benchmark trend-following expectancy during London/NY overlap and verify chop-filter sensitivity (`max_ema21_crosses_20`).
3. **SMC / ICT (`--strategy smc`)**: Validate sweep lookback and FVG/OB fill rate after realistic `1.0 pip` spread.
4. **RSI + Bollinger Reversion (`--strategy rsi`)**: Test separately on low-ADX range days and confirm news blackout protection.
5. **Pivot + Round Number & MACD + EMA**: Backtest last as confirmation/standalone filters and compare multi-strategy confluence (`score >= 80` vs `60–79`).
