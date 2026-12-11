import Badge from './ui/Badge.jsx'
import Card from './ui/Card.jsx'
import Gauge from './ui/Gauge.jsx'
import StatusPill from './ui/StatusPill.jsx'
import { directionMeta, fmtDuration, fmtPct, fmtPips, fmtR, fxPrice } from '../utils/formatters.js'

const PIP_SIZE = 0.0001

function deriveHeroState(activeSignal, latestSignal, cooldownRem, diag, cfg, livePrice, nowSec, loading) {
  const expiryBars = Number(cfg?.global_rules?.signal_expiry_candles ?? 8)
  const tfSecs = cfg?.global_rules?.primary_timeframe === '1h' ? 3600 : 900

  if (activeSignal) {
    const dirUp = String(activeSignal.direction || '').toUpperCase()
    const isBuy = dirUp === 'BUY' || dirUp === 'LONG'
    const entry = Number(activeSignal.entry ?? activeSignal.entry_price ?? 0)
    const sl = Number(activeSignal.sl ?? activeSignal.stop_loss ?? 0)
    const tp1 = Number(activeSignal.tp1 ?? 0)
    const tp2 = Number(activeSignal.tp2 ?? tp1 ?? 0)
    const riskDist = Math.abs(entry - sl)
    const spot = Number(livePrice || entry)
    const statusLow = String(activeSignal.status || '').toLowerCase()

    const distSlPips = spot > 0 && sl > 0 ? Math.abs(sl - spot) / PIP_SIZE : null
    const distTp1Pips = spot > 0 && tp1 > 0 ? Math.abs(tp1 - spot) / PIP_SIZE : null
    const distSlR = riskDist > 0 && spot > 0 ? (isBuy ? (sl - spot) : (spot - sl)) / riskDist : null
    const distTp1R = riskDist > 0 && spot > 0 ? (isBuy ? (tp1 - spot) : (spot - tp1)) / riskDist : null
    const unrealizedR =
      statusLow === 'active' && riskDist > 0 && spot > 0
        ? (isBuy ? spot - entry : entry - spot) / riskDist
        : null

    const expiryAt = Number(activeSignal.created_ts || nowSec) + expiryBars * tfSecs
    const timeToExpirySec = statusLow === 'pending' ? Math.max(0, expiryAt - nowSec) : null

    if (statusLow === 'pending') {
      return {
        signal: activeSignal,
        headline: 'Entry pending',
        actionLine: `Watch ${dirUp} zone near ${fxPrice(entry)} · SL ${fxPrice(sl)} (${Number(activeSignal.sl_pips || 0).toFixed(1)} pips) · TP1 ${fxPrice(tp1)}.`,
        distSlPips,
        distTp1Pips,
        distSlR,
        distTp1R,
        unrealizedR: 0,
        timeToExpirySec,
      }
    }

    const actionLine = activeSignal.tp1_hit
      ? `TP1 reached — book 50% and move SL to breakeven (${fxPrice(entry)}); trailing TP2 (${fxPrice(tp2)}).`
      : `Manual ${dirUp} active at ${fxPrice(entry)} · SL ${fxPrice(sl)} · TP1 ${fxPrice(tp1)} · Lots ${Number(activeSignal.lots || 0).toFixed(2)}.`

    return {
      signal: activeSignal,
      headline: 'Signal active',
      actionLine,
      distSlPips,
      distTp1Pips,
      distSlR,
      distTp1R,
      unrealizedR,
      timeToExpirySec: null,
    }
  }

  if (cooldownRem > 0) {
    return {
      signal: latestSignal,
      headline: 'Cooldown active',
      actionLine: `Standing by — post-signal cooldown ends in ${fmtDuration(cooldownRem)}.`,
      distSlPips: null,
      distTp1Pips: null,
      distSlR: null,
      distTp1R: null,
      unrealizedR: null,
      timeToExpirySec: null,
    }
  }

  if (latestSignal) {
    const pText = latestSignal.realized_pips !== null && latestSignal.realized_pips !== undefined
      ? ` (${fmtPips(latestSignal.realized_pips, true)} / ${fmtR(latestSignal.realized_r)})`
      : ''
    return {
      signal: latestSignal,
      headline: 'Last signal closed',
      actionLine: `Scanning closed EUR/USD candles — last ${latestSignal.strategy || 'setup'} finished ${String(latestSignal.status || '').toUpperCase()}${pText}.`,
      distSlPips: null,
      distTp1Pips: null,
      distSlR: null,
      distTp1R: null,
      unrealizedR: latestSignal.realized_r,
      timeToExpirySec: null,
    }
  }

  return {
    signal: null,
    headline: 'Waiting for EUR/USD setup',
    actionLine: loading
      ? 'Syncing latest 15min / 1H / 4H / 1D EUR/USD candle state.'
      : `${diag?.reason || 'Monitoring closed 15min / 1H / 4H EUR/USD candles across 6 strategies.'}`,
    distSlPips: null,
    distTp1Pips: null,
    distSlR: null,
    distTp1R: null,
    unrealizedR: null,
    timeToExpirySec: null,
  }
}

export default function HeroStatusCard({
  loading,
  activeSignal,
  latestSignal,
  cooldownRem,
  diag,
  cfg,
  livePrice,
  nowSec,
  bucketEstimate,
}) {
  const state = deriveHeroState(activeSignal, latestSignal, cooldownRem, diag, cfg, livePrice, nowSec, loading)
  const sig = state.signal
  const dir = sig ? directionMeta(sig.direction) : null

  return (
    <Card className="space-y-4">
      <div className="space-y-3 border-b border-[var(--border)] pb-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="space-y-1.5 min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-[0.75rem] font-medium uppercase tracking-wider text-[var(--text-muted)]">
                EUR/USD · Phase 1 Signal-Only
              </span>
              <Badge tone="warn">MANUAL EXECUTION</Badge>
              {sig ? <StatusPill status={sig.status} /> : <Badge tone="muted">Scanning</Badge>}
              {sig?.score !== undefined && (
                <Badge tone={Number(sig.score) >= 80 ? 'long' : 'info'}>Score {sig.score}/100</Badge>
              )}
            </div>
            <h1 className="text-[1.75rem] sm:text-[2.5rem] font-semibold leading-[1.15] text-[var(--text)]">
              {state.headline}
            </h1>
          </div>

          <div className="flex flex-col items-start sm:items-end gap-1.5 shrink-0 min-w-[140px]">
            {dir ? (
              <Badge tone={dir.tone} className="text-[0.875rem] px-3 py-1 font-mono">
                {dir.label}
              </Badge>
            ) : (
              <Badge tone="neutral" className="text-[0.875rem] px-3 py-1 font-mono">
                FLAT / STANDBY
              </Badge>
            )}
            <span className="text-[0.75rem] font-mono text-[var(--text-muted)] whitespace-nowrap">
              {sig
                ? `${sig.strategy || sig.setup_type || 'Strategy'} · ${sig.session || 'UTC'} · ${sig.timeframe || '15min'}`
                : '15min · 1H · 4H · 1D'}
            </span>
          </div>
        </div>

        <p className="w-full text-[0.875rem] sm:text-[1rem] text-[var(--text)] bg-[var(--surface-2)] border border-[var(--border)] rounded-[8px] px-3 py-2 font-medium min-h-[52px] sm:min-h-[42px] flex items-center">
          <span>Summary: <span className="font-normal">{state.actionLine}</span></span>
        </p>
      </div>

      <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-8 gap-2.5 text-[0.75rem]">
        <div className="rounded-[8px] border border-[var(--border)] bg-[var(--surface-2)] p-2.5">
          <div className="text-[var(--text-muted)] whitespace-nowrap">Entry</div>
          <div className="font-mono font-semibold text-[0.875rem] tabular-nums mt-0.5 whitespace-nowrap">
            {sig ? fxPrice(sig.entry ?? sig.entry_price) : '—'}
          </div>
        </div>
        <div className="rounded-[8px] border border-[var(--border)] bg-[var(--surface-2)] p-2.5">
          <div className="text-[var(--text-muted)] whitespace-nowrap">
            SL {sig?.sl_pips ? `(${Number(sig.sl_pips).toFixed(1)}p)` : ''}
          </div>
          <div className="font-mono font-semibold text-[0.875rem] text-[var(--short-text)] tabular-nums mt-0.5 whitespace-nowrap">
            {sig ? fxPrice(sig.sl ?? sig.stop_loss) : '—'}
          </div>
        </div>
        <div className="rounded-[8px] border border-[var(--border)] bg-[var(--surface-2)] p-2.5">
          <div className="text-[var(--text-muted)] whitespace-nowrap">
            TP1 {sig?.tp1_pips ? `(${Number(sig.tp1_pips).toFixed(1)}p)` : ''}
          </div>
          <div className="font-mono font-semibold text-[0.875rem] text-[var(--long-text)] tabular-nums mt-0.5 whitespace-nowrap">
            {sig ? fxPrice(sig.tp1) : '—'}
          </div>
        </div>
        <div className="rounded-[8px] border border-[var(--border)] bg-[var(--surface-2)] p-2.5">
          <div className="text-[var(--text-muted)] whitespace-nowrap">
            TP2 {sig?.tp2_pips ? `(${Number(sig.tp2_pips).toFixed(1)}p)` : ''}
          </div>
          <div className="font-mono font-semibold text-[0.875rem] text-[var(--long-text)] tabular-nums mt-0.5 whitespace-nowrap">
            {sig ? fxPrice(sig.tp2) : '—'}
          </div>
        </div>
        <div className="rounded-[8px] border border-[var(--border)] bg-[var(--surface-2)] p-2.5">
          <div className="text-[var(--text-muted)]">Suggested Lots</div>
          <div className="font-mono font-semibold text-[0.875rem] tabular-nums mt-0.5">
            {sig?.lots !== undefined ? `${Number(sig.lots).toFixed(2)} (${sig.risk_pct ?? 1}%)` : '—'}
          </div>
        </div>
        <div className="rounded-[8px] border border-[var(--border)] bg-[var(--surface-2)] p-2.5">
          <div className="text-[var(--text-muted)]">R:R / Dist TP1</div>
          <div className="font-mono font-medium text-[0.875rem] tabular-nums mt-0.5">
            {state.distTp1Pips !== null
              ? `${state.distTp1Pips.toFixed(1)}p (${fmtR(state.distTp1R)})`
              : sig?.rr ? `1:${Number(sig.rr).toFixed(1)}` : '—'}
          </div>
        </div>
        <div className="rounded-[8px] border border-[var(--border)] bg-[var(--surface-2)] p-2.5">
          <div className="text-[var(--text-muted)]">{activeSignal ? 'Unrealized R' : 'Realized R'}</div>
          <div className={`font-mono font-semibold text-[0.875rem] tabular-nums mt-0.5 ${
            (state.unrealizedR ?? 0) > 0 ? 'text-[var(--long-text)]' : (state.unrealizedR ?? 0) < 0 ? 'text-[var(--short-text)]' : 'text-[var(--text)]'
          }`}>
            {fmtR(state.unrealizedR)}
          </div>
        </div>
        <div className="rounded-[8px] border border-[var(--border)] bg-[var(--surface-2)] p-2.5">
          <div className="text-[var(--text-muted)]">Expiry / Status</div>
          <div className="font-mono font-medium text-[0.875rem] tabular-nums mt-0.5">
            {state.timeToExpirySec !== null ? fmtDuration(state.timeToExpirySec) : activeSignal ? 'Active' : sig ? 'Closed' : '—'}
          </div>
        </div>
      </div>

      <Gauge signal={sig} currentPrice={livePrice} />

      <div className="rounded-[8px] border border-[var(--border)] bg-[var(--surface-2)]/70 p-3 flex flex-wrap items-center justify-between gap-2 text-[0.75rem] min-h-[44px]">
        {bucketEstimate ? (
          <>
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-medium text-[var(--text)]">Prior Bucket: {bucketEstimate.label}</span>
              {Number(bucketEstimate.n || 0) < 30 ? (
                <Badge tone="warn">insufficient data (n={bucketEstimate.n})</Badge>
              ) : (
                <Badge tone="long">n={bucketEstimate.n}</Badge>
              )}
            </div>
            <div className="flex flex-wrap items-center gap-4 font-mono tabular-nums">
              <span>P(win) {fmtPct(Number(bucketEstimate.p_win || 0) * 100)}</span>
              <span className="text-[var(--text-muted)]">
                90% CI [{fmtPct(Number(bucketEstimate.p_low || 0) * 100)}, {fmtPct(Number(bucketEstimate.p_high || 0) * 100)}]
              </span>
              <span className={Number(bucketEstimate.ev_R) >= 0 ? 'text-[var(--long-text)] font-semibold' : 'text-[var(--short-text)] font-semibold'}>
                EV {Number(bucketEstimate.ev_R) >= 0 ? '+' : ''}{Number(bucketEstimate.ev_R || 0).toFixed(3)}R
              </span>
            </div>
          </>
        ) : (
          <span className="text-[var(--text-muted)]">
            Educational signals only. Not investment advice. Past performance does not guarantee future results.
          </span>
        )}
      </div>
    </Card>
  )
}
