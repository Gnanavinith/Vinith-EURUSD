/**
 * Complete Trade Auto - Phase 1 Signal-Only API Client
 */

const BASE =
  import.meta.env.VITE_API_BASE ||
  (typeof window !== 'undefined' && window.location.hostname === 'localhost'
    ? 'http://localhost:8000'
    : 'https://complete-trade-auto.onrender.com')

export const API = BASE.replace(/\/$/, '')

/**
 * Returns the WebSocket URL for live signal updates.
 */
export function wsURL() {
  const u = new URL(API)
  u.protocol = u.protocol === 'https:' ? 'wss:' : 'ws:'
  u.pathname = '/ws'
  u.search = ''
  return u.toString()
}

/**
 * Generic JSON fetch helper with detailed error reporting.
 */
export async function fetchJSON(path, options = {}) {
  const r = await fetch(`${API}${path}`, options)
  if (!r.ok) {
    let errMsg = `${path} ${r.status}`
    try {
      const data = await r.json()
      if (data?.detail) errMsg = data.detail
      else if (data?.error) errMsg = typeof data.error === 'string' ? data.error : JSON.stringify(data.error)
    } catch {}
    throw new Error(errMsg)
  }
  return r.json()
}

/**
 * Generic POST request helper.
 */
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
export const scanSignals = () => postJSON('/signals/scan')
export const testTelegram = (msg) =>
  postJSON(`/test-telegram${msg ? `?message=${encodeURIComponent(msg)}` : ''}`)

// Backtesting (Historical SMC Validation)
export const runBacktest = () => fetchJSON('/backtest')

// AI Market Analyst (Google Gemini)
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
  scanSignals,
  testTelegram,
  runBacktest,
  getAIAnalysis,
  generateAIAnalysis,
}

export default api
