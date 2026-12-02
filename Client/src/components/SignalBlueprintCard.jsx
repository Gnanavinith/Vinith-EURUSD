import { fmtPct, fmtR, fmtTimeUTC, money, statusBadgeClass } from '../utils/formatters.js'

function PriceLadder({ signal, currentPrice }) {
  const sl = Number(signal.stop_loss || 0)
  const entry = Number(signal.entry_price || 0)
  const tp1 = Number(signal.tp1 || 0)
  const tp2 = Number(signal.tp2 || tp1 || 0)
  const pts = [sl, entry, tp1, tp2, Number(currentPrice || entry)].filter((v) => v > 0)
  if (pts.length < 2) return null

  const minP = Math.min(...pts)
  const maxP = Math.max(...pts)
  const span = Math.max(1, maxP - minP)
  const pos = (v) => Math.max(2, Math.min(98, ((v - minP) / span) * 100))

  const markers = [
    { label: 'SL', value: sl, tone: 'text-[var(--short)] bg-[var(--short)]' },
    { label: 'ENTRY', value: entry, tone: 'text-[var(--ink)] bg-[var(--ink)]' },
    { label: 'TP1', value: tp1, tone: 'text-[var(--long)] bg-[var(--long)]' },
    { label: 'TP2', value: tp2, tone: 'text-[var(--long)] bg-[var(--long)]' },
  ].filter((m) => m.value > 0)

  return (
    <div className="bg-[var(--paper)] border border-[var(--line)] p-3 space-y-2">
      <div className="flex items-center justify-between font-mono text-[10px] uppercase tracking-wider text-[var(--muted)]">
        <span>Signal Price Ladder</span>
        {currentPrice > 0 && <span>Spot {money(currentPrice)}</span>}
      </div>
      <div className="relative h-7 flex items-center">
        <div className="w-full h-[2px] bg-[var(--line-strong)] relative">
          {currentPrice > 0 && (
            <div
              className="absolute -top-2 w-0.5 h-5 bg-[var(--brass)]"
              style={{ left: `${pos(currentPrice)}%` }}
              title={`Current Price ${money(currentPrice)}`}
            />
          )}
          {markers.map((m) => (
            <div
              key={m.label}
              className="absolute -top-1.5 -translate-x-1/2 flex flex-col items-center"
              style={{ left: `${pos(m.value)}%` }}
            >
              <span className={`w-2.5 h-2.5 border border-white ${m.tone.split(' ')[1]}`} />
            </div>
          ))}
        </div>
      </div>
      <div className="grid grid-cols-4 gap-2 font-mono text-[10px]">
        {markers.map((m) => (
          <div key={m.label} className="truncate">
            <span className="text-[var(--muted)]">{m.label}: </span>
            <span className={`font-medium ${m.tone.split(' ')[0]}`}>{money(m.value)}</span>
          </div>
        ))}
      </div>
    </div>
  )
}

export default function SignalBlueprintCard({
  signal,
  isActive,
  currentPrice,
  bucketEstimate,
  cfg,
  smcDiag,
}) {
  const stopDistPct =
    signal && signal.entry_price && signal.stop_loss
      ? (Math.abs(Number(signal.entry_price) - Number(signal.stop_loss)) / Number(signal.entry_price)) * 100
      : 0

  const isLimit = cfg?.smc?.entry_order_type === 'limit'
  const rtCostPct = isLimit
    ? (Number(cfg?.smc?.maker_fee_pct ?? 0.0002) + Number(cfg?.smc?.taker_fee_pct ?? 0.0005) + Number(cfg?.smc?.slippage_pct ?? 0.0002)) * 100
    : (2 * Number(cfg?.smc?.taker_fee_pct ?? 0.0005) + 2 * Number(cfg?.smc?.slippage_pct ?? 0.0002)) * 100
  const estCostR = stopDistPct > 0 ? rtCostPct / stopDistPct : 0

  return (
    <div className="bg-white border border-[var(--line)] p-4 sm:p-5 flex flex-col justify-between space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--line)] pb-3">
        <div>
          <h2 className="font-display text-lg font-medium leading-tight">
            {isActive ? 'Active Signal Blueprint' : 'Latest Signal Record'}
          </h2>
          <p className="font-mono text-[11px] text-[var(--muted)] mt-0.5">
            {signal ? `${signal.setup_type || 'SMC'} · ${signal.session || 'UTC'} · ${signal.regime || 'REGIME'}` : 'Awaiting valid HTF + sweep + CHoCH/BOS alignment'}
          </p>
        </div>
        <span className="font-mono text-[10px] uppercase tracking-wider px-2 py-1 border border-[var(--line)] bg-[var(--paper)] text-[var(--muted)]">
          Manual Only · Execution Locked
        </span>
      </div>

      {!signal ? (
        <div className="py-10 text-center space-y-2 border border-dashed border-[var(--line)] bg-[var(--paper)]/50 px-4">
          <div className="font-mono text-xs font-medium text-[var(--ink)]">
            No Signal Emitted Yet
          </div>
          <div className="font-mono text-[11px] text-[var(--muted)] max-w-md mx-auto">
            {smcDiag?.reason || 'Engine scans 15m/1H/4H structure every 60 seconds during London (07:00-10:00) & NY (12:30-16:00) UTC.'}
          </div>
        </div>
      ) : (
        <div className="space-y-3 font-mono text-xs">
          <div className="flex flex-wrap items-center justify-between gap-2 bg-[var(--paper)] p-3 border border-[var(--line)]">
            <div className="flex items-center gap-2.5">
              <span
                className={`px-2 py-0.5 text-[11px] font-semibold border ${
                  signal.direction === 'LONG'
                    ? 'bg-[var(--long-bg)] text-[var(--long)] border-[var(--long)]/40'
                    : 'bg-[var(--short-bg)] text-[var(--short)] border-[var(--short)]/40'
                }`}
              >
                {signal.direction}
              </span>
              <span className="font-medium text-[var(--ink)]">{signal.timeframe || '15m'} · {signal.htf_bias || 'HTF'}</span>
            </div>
            <div className="flex items-center gap-2">
              {signal.realized_r !== null && signal.realized_r !== undefined && (
                <span className={`font-semibold ${Number(signal.realized_r) >= 0 ? 'text-[var(--long)]' : 'text-[var(--short)]'}`}>
                  {fmtR(signal.realized_r)}
                </span>
              )}
              <span className={`px-2 py-0.5 text-[10px] border ${statusBadgeClass(signal.status)}`}>
                {signal.status}
              </span>
            </div>
          </div>

          <PriceLadder signal={signal} currentPrice={currentPrice} />

          <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
            <div className="bg-[var(--paper)] p-2.5 border border-[var(--line)]">
              <div className="text-[10px] uppercase text-[var(--muted)]">Stop Width</div>
              <div className="font-medium mt-0.5">{stopDistPct.toFixed(2)}%</div>
            </div>
            <div className="bg-[var(--paper)] p-2.5 border border-[var(--line)]">
              <div className="text-[10px] uppercase text-[var(--muted)]">Est. Cost (R)</div>
              <div className={`font-medium mt-0.5 ${estCostR > 0.25 ? 'text-[var(--short)]' : 'text-[var(--ink)]'}`}>
                {estCostR.toFixed(2)}R ({isLimit ? 'Limit' : 'Mkt'})
              </div>
            </div>
            <div className="bg-[var(--paper)] p-2.5 border border-[var(--line)]">
              <div className="text-[10px] uppercase text-[var(--muted)]">RR (TP1 / TP2)</div>
              <div className="font-medium mt-0.5">1:{signal.rr_ratio} / 1:{signal.rr_tp2 ?? signal.rr_ratio}</div>
            </div>
            <div className="bg-[var(--paper)] p-2.5 border border-[var(--line)]">
              <div className="text-[10px] uppercase text-[var(--muted)]">Entry Zone</div>
              <div className="font-medium mt-0.5 truncate">
                {Array.isArray(signal.entry_zone)
                  ? `${money(signal.entry_zone[0], 0)}-${money(signal.entry_zone[1], 0)}`
                  : money(signal.entry_price)}
              </div>
            </div>
          </div>

          {bucketEstimate && (
            <div className="bg-[var(--brass-soft)] border border-[var(--brass)]/40 p-3 space-y-1.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-[10px] uppercase tracking-wider text-[var(--ink)] font-semibold">
                  Bayesian Prior Bucket: {bucketEstimate.label}
                </span>
                <span
                  className={`text-[10px] px-1.5 py-0.5 border ${
                    bucketEstimate.insufficient_evidence
                      ? 'bg-[var(--amber-bg)] text-[var(--amber)] border-[var(--amber)]/40'
                      : 'bg-[var(--long-bg)] text-[var(--long)] border-[var(--long)]/30'
                  }`}
                >
                  n={bucketEstimate.n} · {bucketEstimate.evidence_flag}
                </span>
              </div>
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-[11px]">
                <div>
                  <span className="text-[var(--muted)]">P(win): </span>
                  <b>{fmtPct(Number(bucketEstimate.p_win || 0) * 100)}</b>
                </div>
                <div>
                  <span className="text-[var(--muted)]">90% CI: </span>
                  <span>[{fmtPct(Number(bucketEstimate.p_low || 0) * 100)}, {fmtPct(Number(bucketEstimate.p_high || 0) * 100)}]</span>
                </div>
                <div>
                  <span className="text-[var(--muted)]">EV: </span>
                  <b className={Number(bucketEstimate.ev_R) >= 0 ? 'text-[var(--long)]' : 'text-[var(--short)]'}>
                    {Number(bucketEstimate.ev_R) >= 0 ? '+' : ''}{Number(bucketEstimate.ev_R || 0).toFixed(3)}R
                  </b>
                </div>
                <div>
                  <span className="text-[var(--muted)]">EV low: </span>
                  <span className={Number(bucketEstimate.ev_low_R) >= 0 ? 'text-[var(--long)]' : 'text-[var(--short)]'}>
                    {Number(bucketEstimate.ev_low_R) >= 0 ? '+' : ''}{Number(bucketEstimate.ev_low_R || 0).toFixed(3)}R
                  </span>
                </div>
              </div>
            </div>
          )}

          <div className="bg-[var(--paper)] p-3 border border-[var(--line)]">
            <div className="text-[10px] uppercase text-[var(--muted)]">Trigger &amp; Timestamp</div>
            <div className="mt-1 font-sans text-xs font-medium text-[var(--ink)]">{signal.reason}</div>
            <div className="mt-1 text-[10px] text-[var(--muted)]">
              {fmtTimeUTC(signal.created_iso)} UTC · ID: {signal.id}
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
