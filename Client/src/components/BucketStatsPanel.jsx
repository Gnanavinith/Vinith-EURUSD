import { useMemo, useState } from 'react'
import { fmtPct } from '../utils/formatters.js'

const DIM_LABELS = [
  { key: 'all', label: 'All Dimensions' },
  { key: 'global', label: 'Global' },
  { key: 'setup_type', label: 'Setup Type' },
  { key: 'session', label: 'Session' },
  { key: 'regime', label: 'Regime' },
  { key: 'htf_bias', label: 'HTF Bias' },
  { key: 'setup_x_session', label: 'Setup x Session' },
  { key: 'setup_x_regime', label: 'Setup x Regime' },
]

export default function BucketStatsPanel({ bucketData, onRefresh, loading }) {
  const [dimFilter, setDimFilter] = useState('all')
  const [sortBy, setSortBy] = useState('n')

  const meta = bucketData?.meta || {}

  const rows = useMemo(() => {
    const list = Object.values(bucketData?.buckets || {})
    const filtered = dimFilter === 'all' ? list : list.filter((b) => b.dimension === dimFilter)
    return filtered.slice().sort((a, b) => {
      if (sortBy === 'ev') return Number(b.ev_R || 0) - Number(a.ev_R || 0)
      if (sortBy === 'p_win') return Number(b.p_win || 0) - Number(a.p_win || 0)
      return Number(b.n || 0) - Number(a.n || 0)
    })
  }, [bucketData, dimFilter, sortBy])

  return (
    <div className="bg-white border border-[var(--line)] p-4 sm:p-5 space-y-4">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 border-b border-[var(--line)] pb-3">
        <div>
          <h2 className="font-display text-lg font-medium">
            Bayesian Bucket Posteriors &amp; Credible Intervals
          </h2>
          <p className="font-mono text-[11px] text-[var(--muted)] mt-0.5">
            Prior Beta({meta.prior_alpha ?? 2}, {meta.prior_beta ?? 3}) · Shrinkage M={meta.shrinkage_strength ?? 10} · Payoff M_r={meta.payoff_shrinkage_strength ?? 5} · Min n={meta.min_bucket_n ?? 30}
          </p>
        </div>
        <button
          type="button"
          onClick={onRefresh}
          disabled={loading}
          className="self-start sm:self-auto border border-[var(--line)] bg-[var(--paper)] font-mono text-[11px] uppercase tracking-wider px-3 py-1.5 hover:bg-white disabled:opacity-50 cursor-pointer"
        >
          {loading ? 'Refreshing...' : 'Refresh Stats'}
        </button>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap gap-1.5">
          {DIM_LABELS.map((d) => (
            <button
              key={d.key}
              type="button"
              onClick={() => setDimFilter(d.key)}
              className={`font-mono text-[10px] uppercase tracking-wider px-2.5 py-1 border cursor-pointer transition-colors ${
                dimFilter === d.key
                  ? 'bg-[var(--ink)] text-white border-[var(--ink)]'
                  : 'bg-[var(--paper)] text-[var(--muted)] border-[var(--line)] hover:text-[var(--ink)]'
              }`}
            >
              {d.label}
            </button>
          ))}
        </div>

        <label className="flex items-center gap-2 font-mono text-[10px] uppercase tracking-wider text-[var(--muted)]">
          Sort
          <select
            value={sortBy}
            onChange={(e) => setSortBy(e.target.value)}
            className="bg-white border border-[var(--line)] text-[var(--ink)] text-xs px-2 py-1 normal-case tracking-normal"
          >
            <option value="n">Sample size (n)</option>
            <option value="ev">Highest EV_R</option>
            <option value="p_win">Highest P(win)</option>
          </select>
        </label>
      </div>

      {rows.length === 0 ? (
        <div className="py-10 text-center font-mono text-xs text-[var(--muted)] border border-dashed border-[var(--line)] bg-[var(--paper)]/50">
          No Bayesian bucket statistics loaded yet. Populate Server/data/bucket_stats.json or close live signals to compute posteriors.
        </div>
      ) : (
        <div className="overflow-x-auto max-h-[540px] overflow-y-auto border border-[var(--line)] font-mono text-xs">
          <table className="w-full text-left min-w-[920px]">
            <thead className="bg-[var(--paper)] border-b border-[var(--line)] text-[10px] uppercase tracking-widest text-[var(--muted)] sticky top-0 z-10">
              <tr>
                <th className="p-2.5">Dimension / Bucket</th>
                <th className="p-2.5 text-right">n</th>
                <th className="p-2.5 text-center">W / L / BE</th>
                <th className="p-2.5 text-right">Raw WR</th>
                <th className="p-2.5">Posterior P(win) &amp; 90% CI</th>
                <th className="p-2.5 text-right">AvgW / AvgL</th>
                <th className="p-2.5 text-right">EV_R</th>
                <th className="p-2.5 text-right">ev_low_R</th>
                <th className="p-2.5">Evidence</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--line)]">
              {rows.map((b) => {
                const loPct = Math.max(0, Math.min(100, Number(b.p_low || 0) * 100))
                const hiPct = Math.max(loPct, Math.min(100, Number(b.p_high || 0) * 100))
                const meanPct = Math.max(0, Math.min(100, Number(b.p_win || 0) * 100))
                return (
                  <tr key={b.key} className="hover:bg-[var(--paper)]/70">
                    <td className="p-2.5">
                      <div className="font-medium text-[var(--ink)]">{b.label}</div>
                      <div className="text-[10px] text-[var(--muted)]">{b.dimension}</div>
                    </td>
                    <td className="p-2.5 text-right font-semibold">{b.n}</td>
                    <td className="p-2.5 text-center text-[var(--muted)]">{b.wins}/{b.losses}/{b.be}</td>
                    <td className="p-2.5 text-right">{fmtPct(Number(b.raw_win_rate || 0) * 100)}</td>
                    <td className="p-2.5 min-w-[210px]">
                      <div className="flex items-center justify-between text-[11px] mb-1">
                        <b>{fmtPct(meanPct)}</b>
                        <span className="text-[var(--muted)]">[{loPct.toFixed(1)}%, {hiPct.toFixed(1)}%]</span>
                      </div>
                      <div className="w-full h-1.5 bg-[var(--paper)] border border-[var(--line)] relative">
                        <div
                          className="absolute top-0 bottom-0 bg-[var(--brass)]/45"
                          style={{ left: `${loPct}%`, width: `${Math.max(1, hiPct - loPct)}%` }}
                        />
                        <div
                          className="absolute -top-0.5 -bottom-0.5 w-0.5 bg-[var(--ink)]"
                          style={{ left: `${meanPct}%` }}
                        />
                      </div>
                    </td>
                    <td className="p-2.5 text-right text-[var(--muted)]">
                      {Number(b.avg_win_R || 0).toFixed(2)}R / {Number(b.avg_loss_R || 0).toFixed(2)}R
                    </td>
                    <td className={`p-2.5 text-right font-semibold ${Number(b.ev_R) >= 0 ? 'text-[var(--long)]' : 'text-[var(--short)]'}`}>
                      {Number(b.ev_R) >= 0 ? '+' : ''}{Number(b.ev_R || 0).toFixed(3)}R
                    </td>
                    <td className={`p-2.5 text-right ${Number(b.ev_low_R) >= 0 ? 'text-[var(--long)]' : 'text-[var(--short)]'}`}>
                      {Number(b.ev_low_R) >= 0 ? '+' : ''}{Number(b.ev_low_R || 0).toFixed(3)}R
                    </td>
                    <td className="p-2.5">
                      <span
                        className={`px-1.5 py-0.5 text-[10px] border whitespace-nowrap ${
                          b.insufficient_evidence
                            ? 'bg-[var(--amber-bg)] text-[var(--amber)] border-[var(--amber)]/35'
                            : 'bg-[var(--long-bg)] text-[var(--long)] border-[var(--long)]/30'
                        }`}
                      >
                        {b.evidence_flag}
                      </span>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}
