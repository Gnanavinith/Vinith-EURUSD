export const money = (v, decimals = 2) =>
  `$${Number(v ?? 0).toLocaleString(undefined, { maximumFractionDigits: decimals })}`

export const fmtR = (v) => {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return '-'
  const n = Number(v)
  return `${n >= 0 ? '+' : ''}${n.toFixed(2)}R`
}

export const fmtPct = (v, digits = 1) => {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return '-'
  return `${Number(v).toFixed(digits)}%`
}

export const fmtTimeUTC = (isoOrTs) => {
  if (!isoOrTs) return '-'
  if (typeof isoOrTs === 'number') {
    return new Date(isoOrTs * 1000).toISOString().slice(0, 16).replace('T', ' ')
  }
  return String(isoOrTs).slice(0, 16).replace('T', ' ')
}

export function statusBadgeClass(st) {
  switch (st) {
    case 'ACTIVE':
      return 'bg-[var(--long-bg)] text-[var(--long)] border-[var(--long)]/30'
    case 'PENDING_ENTRY':
      return 'bg-[var(--amber-bg)] text-[var(--amber)] border-[var(--amber)]/35'
    case 'TP1_HIT':
    case 'TP2_HIT':
      return 'bg-[var(--long-bg)] text-[var(--long)] border-[var(--long)]/30'
    case 'SL_HIT':
      return 'bg-[var(--short-bg)] text-[var(--short)] border-[var(--short)]/30'
    case 'EXPIRED':
    case 'INVALIDATED':
    default:
      return 'bg-[var(--paper)] text-[var(--muted)] border-[var(--line)]'
  }
}

export function downloadCSV(filename, rows) {
  if (!rows || !rows.length) return
  const cols = Object.keys(rows[0])
  const esc = (v) => `"${String(v ?? '').replace(/"/g, '""')}"`
  const csv = [
    cols.join(','),
    ...rows.map((r) => cols.map((c) => esc(r[c])).join(',')),
  ].join('\n')
  const url = URL.createObjectURL(new Blob([csv], { type: 'text/csv' }))
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  a.click()
  URL.revokeObjectURL(url)
}

export const tapePnl = (tr) => {
  const v = tr.pnl ?? tr.net_pnl ?? tr.unrealized_pnl
  return v === undefined || v === null ? null : Number(v)
}
