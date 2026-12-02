/**
 * Complete Trade Auto - Phase 1 Signal-Only API Client
 */

const BASE =
  import.meta.env.VITE_API_BASE ||
  (typeof window !== 'undefined' && window.location.hostname === 'localhost'
    ? 'http://localhost:8000'
    : 'https://complete-trade-auto.onrender.com')

export const API = BASE.replace(/\/$/, '')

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
  return fetchJSON(path, {
    method: 'POST',
    headers,
    body: bodyStr,
  })
}

/* -------------------------------------------------------------------------
   Phase 1 Signal-Only Endpoint Services (No Trade Execution)
   ------------------------------------------------------------------------- */

export const getStatus = () => fetchJSON('/status')
export const getConfig = () => fetchJSON('/config')
export const getSymbols = () => fetchJSON('/symbols')
export const getSignals = (limit = 100) => fetchJSON(`/signals?limit=${limit}`)
export const getSignalStats = () => fetchJSON('/signals/stats')
export const getBucketStats = () => fetchJSON('/stats/buckets')
export const getLastDecision = () => fetchJSON('/debug/last-decision')
export const scanSignals = () => postJSON('/signals/scan')
export const testTelegram = (msg) =>
  postJSON(`/test-telegram${msg ? `?message=${encodeURIComponent(msg)}` : ''}`)

export const runBacktest = (params = {}) => {
  const qs = new URLSearchParams()
  if (params.entry_order_type) qs.set('entry_order_type', params.entry_order_type)
  if (params.max_cost_r !== undefined && params.max_cost_r !== null && params.max_cost_r !== '') {
    qs.set('max_cost_r', String(params.max_cost_r))
  }
  if (params.timeframe) qs.set('timeframe', params.timeframe)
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
  getStatus,
  getConfig,
  getSymbols,
  getSignals,
  getSignalStats,
  getBucketStats,
  getLastDecision,
  scanSignals,
  testTelegram,
  runBacktest,
  getAIAnalysis,
  generateAIAnalysis,
}

export default api
