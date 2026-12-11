import { fxPrice } from '../../utils/formatters.js'

export default function Gauge({ signal, currentPrice }) {
  if (!signal) {
    return (
      <div className="rounded-[8px] border border-[var(--border)] bg-[var(--surface-2)] p-3 space-y-2.5 min-h-[108px] flex flex-col justify-between">
        <div className="flex items-center justify-between text-[0.75rem]">
          <span className="font-medium text-[var(--text-muted)]">Price Ladder Gauge</span>
          <span className="font-mono text-[var(--text-muted)] tabular-nums">
            {currentPrice > 0 ? `Spot: ${fxPrice(currentPrice)}` : 'Spot: —'}
          </span>
        </div>
        <div className="h-8 flex items-center">
          <div className="w-full h-1.5 rounded-full bg-[var(--border)]" />
        </div>
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 font-mono text-[0.75rem] text-[var(--text-muted)]">
          <div className="rounded-[6px] bg-[var(--surface)] px-2 py-1 border border-[var(--border)]">SL —</div>
          <div className="rounded-[6px] bg-[var(--surface)] px-2 py-1 border border-[var(--border)]">Entry —</div>
          <div className="rounded-[6px] bg-[var(--surface)] px-2 py-1 border border-[var(--border)]">TP1 —</div>
          <div className="rounded-[6px] bg-[var(--surface)] px-2 py-1 border border-[var(--border)]">TP2 —</div>
        </div>
      </div>
    )
  }

  const sl = Number(signal.sl || signal.stop_loss || 0)
  const entry = Number(signal.entry || signal.entry_price || 0)
  const tp1 = Number(signal.tp1 || 0)
  const tp2 = Number(signal.tp2 || tp1 || 0)
  const spot = Number(currentPrice || 0)
  const zone = Array.isArray(signal.entry_zone) && signal.entry_zone.length === 2
    ? [Number(signal.entry_zone[0]), Number(signal.entry_zone[1])]
    : null

  const pts = [sl, entry, tp1, tp2, spot, ...(zone || [])].filter((v) => Number.isFinite(v) && v > 0)
  if (pts.length < 2) return null

  const minP = Math.min(...pts)
  const maxP = Math.max(...pts)
  const span = Math.max(0.0001, maxP - minP)
  const pct = (v) => Math.max(2, Math.min(98, ((v - minP) / span) * 100))

  const nodes = [
    { key: 'SL', value: sl, dot: 'bg-[var(--short)]', txt: 'text-[var(--short-text)]' },
    { key: 'Entry', value: entry, dot: 'bg-[var(--primary)]', txt: 'text-[var(--primary)]' },
    { key: 'TP1', value: tp1, dot: 'bg-[var(--long)]', txt: 'text-[var(--long-text)]' },
    { key: 'TP2', value: tp2, dot: 'bg-[var(--long)]', txt: 'text-[var(--long-text)]' },
  ].filter((n) => n.value > 0)

  const zoneLeft = zone ? pct(Math.min(zone[0], zone[1])) : 0
  const zoneWidth = zone ? Math.max(2, pct(Math.max(zone[0], zone[1])) - zoneLeft) : 0

  return (
    <div className="rounded-[8px] border border-[var(--border)] bg-[var(--surface-2)] p-3 space-y-2.5">
      <div className="flex flex-wrap items-center justify-between gap-2 text-[0.75rem]">
        <span className="font-medium text-[var(--text-muted)]">Price Ladder Gauge (EUR/USD)</span>
        {spot > 0 && (
          <span className="font-mono font-medium text-[var(--text)] tabular-nums">
            Spot: {fxPrice(spot)}
          </span>
        )}
      </div>

      <div className="relative h-8 flex items-center" role="img" aria-label="Signal SL, Entry, TP1, TP2, and Spot gauge">
        <div className="w-full h-1.5 rounded-full bg-[var(--border)] relative">
          {zone && (
            <div
              className="absolute top-0 bottom-0 rounded-full bg-[var(--primary)]/30"
              style={{ left: `${zoneLeft}%`, width: `${zoneWidth}%` }}
              title={`Entry zone ${fxPrice(zone[0])} – ${fxPrice(zone[1])}`}
            />
          )}
          {nodes.map((n) => (
            <div
              key={n.key}
              className="absolute top-1/2 -translate-y-1/2 -translate-x-1/2"
              style={{ left: `${pct(n.value)}%` }}
              title={`${n.key}: ${fxPrice(n.value)}`}
            >
              <span className={`block w-3 h-3 rounded-full border-2 border-[var(--surface)] ${n.dot}`} />
            </div>
          ))}
          {spot > 0 && (
            <div
              className="absolute -top-2 -bottom-2 -translate-x-1/2 w-0.5 bg-[var(--text)]"
              style={{ left: `${pct(spot)}%` }}
              title={`Spot price: ${fxPrice(spot)}`}
            />
          )}
        </div>
      </div>

      <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 font-mono text-[0.75rem] tabular-nums">
        {nodes.map((n) => (
          <div key={n.key} className="flex items-center justify-between sm:justify-start gap-1.5 rounded-[6px] bg-[var(--surface)] px-2 py-1 border border-[var(--border)]">
            <span className="text-[var(--text-muted)]">{n.key}</span>
            <span className={`font-semibold ${n.txt}`}>{fxPrice(n.value)}</span>
          </div>
        ))}
      </div>
    </div>
  )
}
