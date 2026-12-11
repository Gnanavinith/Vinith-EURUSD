/**
 * EUR/USD Signal-Only Forex API Client & Normalizers
 */

const BASE =
  import.meta.env.VITE_API_BASE ||
  (typeof window !== 'undefined' && window.location.hostname === 'localhost'
    ? 'http://localhost:8000'
    : 'https://complete-trade-auto-eurusd-backend.onrender.com')

export const API = BASE.replace(/\/$/, '')

function sanitizeIndicator(val) {
  if (val === null || val === undefined || val === '') return null
  const n = Number(val)
  if (!Number.isFinite(n) || n <= 0) return null
  return n
}

export function normalizeStatusResponse(raw) {
  if (!raw || typeof raw !== 'object') return raw
  const diag = { ...(raw.diagnostic || {}) }
  const adx = sanitizeIndicator(diag.adx)
  const atr = sanitizeIndicator(diag.atr)
  const rsi = sanitizeIndicator(diag.rsi)
  return {
    ...raw,
    diagnostic: {
      ...diag,
      adx,
      atr,
      rsi,
    },
  }
}

export function wsURL() {
  const u = new URL(API)
  u.protocol = u.protocol === 'https:' ? 'wss:' : 'ws:'
  u.pathname = '/ws'
  u.search = ''
  return u.toString()
}

export async function fetchJSON(path, options = {}) {
  const r = await fetch(`${API}${path}`, options)
  if (!r.ok) {
    let errMsg = `${path} ${r.status}`
    try {
      const data = await r.json()
      if (data?.detail) errMsg = data.detail
      else if (data?.error) errMsg = typeof data.error === 'string' ? data.error : JSON.stringify(data.error)
    } catch {
      // ignore non-JSON body
    }
    throw new Error(errMsg)
  }
  return r.json()
}

export async function postJSON(path, body = null) {
  const headers = {}
  let bodyStr
  if (body !== null && body !== undefined) {
    headers['Content-Type'] = 'application/json'
    bodyStr = JSON.stringify(body)
  }
  return fetchJSON(path, { method: 'POST', headers, body: bodyStr })
}

export const getStatus = async () => normalizeStatusResponse(await fetchJSON('/status'))
export const getConfig = () => fetchJSON('/config')
export const getSymbols = () => fetchJSON('/symbols')
export const getSignals = async (limit = 100, page = 1) => {
  const res = await fetchJSON(`/api/eurusd/signals?page=${page}&limit=${limit}`)
  return Array.isArray(res?.items) ? res.items : []
}
export const getPagedSignals = (page = 1, limit = 50, status = null, strategy = null) => {
  const qs = new URLSearchParams({ page: String(page), limit: String(limit) })
  if (status) qs.set('status', status)
  if (strategy) qs.set('strategy', strategy)
  return fetchJSON(`/api/eurusd/signals?${qs.toString()}`)
}
export const getSignalStats = () => fetchJSON('/api/eurusd/stats')
export const getCandles = (interval = '15min', limit = 300) =>
  fetchJSON(`/api/eurusd/candles?interval=${encodeURIComponent(interval)}&limit=${limit}`)
export const getBucketStats = () => fetchJSON('/stats/buckets')
export const getLastDecision = () => fetchJSON('/debug/last-decision')
export const scanSignals = () => postJSON('/signals/scan')
export const testTelegram = (msg) =>
  postJSON(`/test-telegram${msg ? `?message=${encodeURIComponent(msg)}` : ''}`)

export const runBacktest = (params = {}) => {
  const qs = new URLSearchParams()
  if (params.strategy) qs.set('strategy', params.strategy)
  if (params.spread_pips !== undefined && params.spread_pips !== null && params.spread_pips !== '') {
    qs.set('spread_pips', String(params.spread_pips))
  }
  if (params.slippage_pips !== undefined && params.slippage_pips !== null && params.slippage_pips !== '') {
    qs.set('slippage_pips', String(params.slippage_pips))
  }
  if (params.limit) qs.set('limit', String(params.limit))
  const suffix = qs.toString() ? `?${qs.toString()}` : ''
  return fetchJSON(`/backtest${suffix}`)
}

export const getAIAnalysis = () => fetchJSON('/ai-analysis')
export const generateAIAnalysis = (sendNotifications = false) =>
  postJSON(`/ai-analysis/generate?send_notifications=${Boolean(sendNotifications)}`)

const api = {
  API,
  wsURL,
  fetchJSON,
  postJSON,
  normalizeStatusResponse,
  getStatus,
  getConfig,
  getSymbols,
  getSignals,
  getPagedSignals,
  getSignalStats,
  getCandles,
  getBucketStats,
  getLastDecision,
  scanSignals,
  testTelegram,
  runBacktest,
  getAIAnalysis,
  generateAIAnalysis,
}

export default api
