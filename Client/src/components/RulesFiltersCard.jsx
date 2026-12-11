import { useState } from 'react'
import Card from './ui/Card.jsx'
import { IndicatorValue } from './ui/Tooltip.jsx'

export default function RulesFiltersCard({ cfg, diag, status }) {
  const [open, setOpen] = useState(false)

  const strats = cfg?.strategies || {}
  const activeStrats = [
    strats.london_breakout && 'London Breakout',
    strats.ema_pullback && 'EMA Pullback',
    strats.rsi_bb_reversion && 'RSI+BB Reversion',
    strats.pivot_round && 'Pivots+Round',
    strats.macd_ema && 'MACD+EMA',
    strats.smc && 'SMC/ICT',
    strats.harmonics && 'Harmonics',
  ].filter(Boolean)

  const rows = [
    { label: 'HTF Bias (4H / 1H)', val: diag?.htf_bias ?? 'SCANNING' },
    { label: 'Market Regime', val: diag?.regime || 'SCANNING' },
    { label: 'Active Strategies', val: activeStrats.length ? activeStrats.join(' · ') : '6 Core Strategies' },
    { label: 'Sessions (UTC)', val: 'London 07:00–16:00 · NY 12:00–21:00 (Overlap 12–16)' },
    { label: 'News Blackout Guard', val: `±${cfg?.global_rules?.news_blackout_minutes ?? 30}m (NFP / CPI / FOMC / ECB)` },
    {
      label: 'Confluence & Limits',
      val: `Min Score ${cfg?.global_rules?.min_confluence_score ?? 60} · Max ${cfg?.global_rules?.max_signals_per_day ?? 2}/day · ${cfg?.global_rules?.signal_expiry_candles ?? 8} bar expiry`,
    },
    {
      label: 'Spread & Slippage',
      val: `Spread ${cfg?.instrument?.spread_pips ?? 1.0} pips · Slippage ${cfg?.instrument?.slippage_pips ?? 0.2} pips`,
    },
    {
      label: 'Twelve Data Credits',
      val: `${status?.credits_used_today ?? 0} / ${status?.credits_safe_cap ?? 640} safe (${status?.credits_daily_limit ?? 800} limit)`,
    },
  ]

  return (
    <Card padding="p-4">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        className="w-full min-h-[44px] flex items-center justify-between gap-3 text-left cursor-pointer"
      >
        <div>
          <h2 className="text-[1rem] font-semibold text-[var(--text)]">Rules, Strategies &amp; Credit Budget</h2>
          <p className="text-[0.75rem] text-[var(--text-muted)]">
            {cfg?.global_rules?.primary_timeframe || '15min'} EUR/USD closed-candle scanner, session/news guards, and live telemetry
          </p>
        </div>
        <span className="font-mono text-[0.75rem] text-[var(--text-muted)] border border-[var(--border)] rounded-[8px] px-2.5 py-1 bg-[var(--surface-2)] shrink-0">
          {open ? 'Hide' : 'Expand'}
        </span>
      </button>

      {open && (
        <div className="mt-4 pt-4 border-t border-[var(--border)] space-y-3">
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
            <div className="rounded-[8px] border border-[var(--border)] bg-[var(--surface-2)] p-3 flex items-center justify-between">
              <span className="text-[0.75rem] text-[var(--text-muted)]">ADX (14)</span>
              <IndicatorValue label="ADX" value={diag?.adx} />
            </div>
            <div className="rounded-[8px] border border-[var(--border)] bg-[var(--surface-2)] p-3 flex items-center justify-between">
              <span className="text-[0.75rem] text-[var(--text-muted)]">ATR (14) Pips</span>
              <IndicatorValue label="ATR (pips)" value={diag?.atr_pips} />
            </div>
            <div className="rounded-[8px] border border-[var(--border)] bg-[var(--surface-2)] p-3 flex items-center justify-between">
              <span className="text-[0.75rem] text-[var(--text-muted)]">Market Status</span>
              <span className="font-mono text-[0.75rem] font-semibold text-[var(--text)]">
                {status?.market_open === false ? status?.market_status : 'OPEN'}
              </span>
            </div>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5 text-[0.875rem]">
            {rows.map((r) => (
              <div
                key={r.label}
                className="flex items-center justify-between gap-2 rounded-[8px] border border-[var(--border)] bg-[var(--surface-2)]/60 px-3 py-2"
              >
                <span className="text-[var(--text-muted)] text-[0.75rem]">{r.label}</span>
                <span className="font-mono text-[0.75rem] font-medium text-[var(--text)] text-right">{r.val}</span>
              </div>
            ))}
          </div>
        </div>
      )}
    </Card>
  )
}
