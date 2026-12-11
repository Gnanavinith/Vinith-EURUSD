export const fxPrice = (v, decimals = 5) => {
  if (v === null || v === undefined || v === '' || Number.isNaN(Number(v)) || Number(v) === 0) return '—'
  return Number(v).toFixed(decimals)
}

export const fmtPips = (v, signed = false) => {
  if (v === null || v === undefined || v === '' || Number.isNaN(Number(v))) return '—'
  const n = Number(v)
  const sign = signed && n > 0 ? '+' : ''
  return `${sign}${n.toFixed(1)} pips`
}

export const money = (v, decimals = 2) => {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return '—'
  return `$${Number(v).toLocaleString(undefined, { maximumFractionDigits: decimals })}`
}

export const fmtR = (v) => {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return '—'
  const n = Number(v)
  return `${n >= 0 ? '+' : ''}${n.toFixed(2)}R`
}

export const fmtPct = (v, digits = 1) => {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return '—'
  return `${Number(v).toFixed(digits)}%`
}

export const fmtDuration = (secs) => {
  const s = Math.max(0, Math.round(Number(secs || 0)))
  if (s < 60) return `${s}s`
  const m = Math.floor(s / 60)
  if (m < 60) return `${m}m ${s % 60}s`
  const h = Math.floor(m / 60)
  return `${h}h ${m % 60}m`
}

export const fmtTimeUTC = (isoOrTs) => {
  if (!isoOrTs) return '—'
  try {
    const d = typeof isoOrTs === 'number' ? new Date(isoOrTs * 1000) : new Date(isoOrTs)
    if (Number.isNaN(d.getTime())) return '—'
    return d.toISOString().slice(0, 16).replace('T', ' ')
  } catch {
    return '—'
  }
}

export function statusMeta(st) {
  const norm = String(st || '').toLowerCase()
  switch (norm) {
    case 'pending':
    case 'pending_entry':
      return { tone: 'info', label: 'Pending', glyph: '◷' }
    case 'active':
      return { tone: 'primary', label: 'Active', glyph: '●' }
    case 'tp1':
    case 'tp1_hit':
      return { tone: 'long', label: 'TP1 Hit', glyph: '✓' }
    case 'tp2':
    case 'tp2_hit':
      return { tone: 'long', label: 'TP2 Hit', glyph: '✓' }
    case 'sl':
    case 'sl_hit':
      return { tone: 'short', label: 'SL Hit', glyph: '✕' }
    case 'expired':
      return { tone: 'muted', label: 'Expired', glyph: '—' }
    case 'invalidated':
      return { tone: 'muted', label: 'Invalidated', glyph: '—' }
    default:
      return { tone: 'muted', label: st || 'Unknown', glyph: '•' }
  }
}

export function directionMeta(dir) {
  const up = String(dir || '').toUpperCase()
  if (up === 'BUY' || up === 'LONG') return { label: '▲ BUY', tone: 'long', textClass: 'text-[var(--long-text)]' }
  if (up === 'SELL' || up === 'SHORT') return { label: '▼ SELL', tone: 'short', textClass: 'text-[var(--short-text)]' }
  return { label: up || '—', tone: 'muted', textClass: 'text-[var(--text-muted)]' }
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
