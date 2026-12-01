import { useState, useEffect, useCallback, useMemo } from 'react'
import {
  ResponsiveContainer, AreaChart, Area, LineChart, Line, BarChart, Bar, Cell,
  XAxis, YAxis, CartesianGrid, Tooltip, ReferenceLine,
} from 'recharts'
import {
  wsURL,
  getStatus,
  getConfig,
  getSymbols,
  getSignals,
  scanSignals as apiScanSignals,
  testTelegram as apiTestTelegram,
  runBacktest as apiRunBacktest,
} from './Api.jsx'
import ChartCard from './components/ChartCard.jsx'
import Select from './components/Select.jsx'
import FilterBar from './components/FilterBar.jsx'
import TradingViewChart from './components/TradingViewChart.jsx'
import AIAnalystCard from './components/AIAnalystCard.jsx'
import { money, downloadCSV } from './utils/formatters.js'

const GREEN = '#1A9E63'
const RED = '#DC2626'
const INK = '#1a1a1a'
const GRID = '#e6e3dc'
const AXIS = { fontSize: 10, fontFamily: 'monospace', fill: '#8a8578' }
const TIP = { fontFamily: 'monospace', fontSize: 11, border: '1px solid #e6e3dc', borderRadius: 0 }

function statusBadgeClass(st) {
  switch (st) {
    case 'ACTIVE':
      return 'bg-emerald-100 text-emerald-800 border-emerald-300'
    case 'PENDING_ENTRY':
      return 'bg-amber-100 text-amber-800 border-amber-300'
    case 'TP1_HIT':
    case 'TP2_HIT':
      return 'bg-emerald-50 text-emerald-700 border-emerald-300'
    case 'SL_HIT':
      return 'bg-red-100 text-red-700 border-red-300'
    case 'EXPIRED':
    case 'INVALIDATED':
    default:
      return 'bg-slate-100 text-slate-700 border-slate-300'
  }
}

export default function App() {
  const [status, setStatus] = useState(null)
  const [cfg, setCfg] = useState(null)
  const [symbols, setSymbols] = useState([])
  const [signals, setSignals] = useState([])
  const [backtest, setBacktest] = useState(null)
  const [wsOk, setWsOk] = useState(false)
  const [err, setErr] = useState(null)
  const [notice, setNotice] = useState(null)
  const [scanning, setScanning] = useState(false)
  const [testingTg, setTestingTg] = useState(false)
  const [loadingBt, setLoadingBt] = useState(false)
  const [priceHistory, setPriceHistory] = useState([])
  const [manualBal, setManualBal] = useState(() => {
    try {
      return localStorage.getItem('cta_manual_balance_inr') || ''
    } catch { return '' }
  })
  const [editingBal, setEditingBal] = useState(false)
  const [balDraft, setBalDraft] = useState('')

  // backtest table filters
  const [btSide, setBtSide] = useState('all')
  const [btResult, setBtResult] = useState('all')
  const [btReason, setBtReason] = useState('all')
  const [btSort, setBtSort] = useState('order')

  // signal history filters
  const [sigStatus, setSigStatus] = useState('all')
  const [sigDir, setSigDir] = useState('all')
  const [sigSearch, setSigSearch] = useState('')
  const [sigSort, setSigSort] = useState('latest')

  const fetchAll = useCallback(async () => {
    try {
      const [st, c, s, sigs] = await Promise.all([
        getStatus().catch(() => null),
        getConfig().catch(() => null),
        getSymbols().catch(() => null),
        getSignals(100).catch(() => null),
      ])
      if (st) setStatus(st)
      if (c) setCfg(c)
      if (Array.isArray(s)) setSymbols(s)
      if (Array.isArray(sigs)) setSignals(sigs)
      setErr(null)
    } catch (e) { setErr(String(e)) }
  }, [])

  useEffect(() => {
    fetchAll()
    const id = setInterval(fetchAll, 10000)
    return () => clearInterval(id)
  }, [fetchAll])

  // WebSocket live updates
  useEffect(() => {
    let ws
    let retry
    const connect = () => {
      try {
        ws = new WebSocket(wsURL())
        ws.onopen = () => setWsOk(true)
        ws.onclose = () => { setWsOk(false); retry = setTimeout(connect, 2500) }
        ws.onerror = () => { try { ws.close() } catch {} }
        ws.onmessage = (ev) => {
          try {
            const msg = JSON.parse(ev.data)
            if (msg.type === 'init' && msg.status) setStatus(msg.status)
            else if (msg.type === 'signal_update') fetchAll()
          } catch {}
        }
      } catch { retry = setTimeout(connect, 3000) }
    }
    connect()
    return () => { try { ws && ws.close() } catch {}; clearTimeout(retry) }
  }, [fetchAll])

  const scanNow = async () => {
    setScanning(true)
    setNotice(null)
    try {
      const res = await apiScanSignals()
      await fetchAll()
      setNotice({ ok: true, text: `Scan complete: ${res.action}${res.reason ? ` — ${res.reason}` : ''}` })
    } catch (e) {
      setNotice({ ok: false, text: String(e) })
    } finally {
      setScanning(false)
    }
  }

  const sendTestTelegram = async () => {
    setTestingTg(true)
    setNotice(null)
    try {
      const res = await apiTestTelegram()
      setNotice({ ok: Boolean(res.success), text: res.success ? 'Telegram test alert delivered.' : `Telegram: ${res.detail}` })
    } catch (e) {
      setNotice({ ok: false, text: String(e) })
    } finally {
      setTestingTg(false)
    }
  }

  const runBacktest = async () => {
    setLoadingBt(true)
    try {
      const res = await apiRunBacktest()
      setBacktest(res)
    } catch (e) {
      setErr(String(e))
    } finally {
      setLoadingBt(false)
    }
  }

  const btcPrice = symbols[0]?.price || status?.price || 65000
  const activeSignal = status?.active_signal || null
  const latestSignal = activeSignal || status?.latest_signal || signals[0] || null
  const stats = status?.stats || {}

  useEffect(() => {
    const p = symbols[0]?.price || status?.price
    if (!p) return
    const t = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })
    setPriceHistory((prev) => [...prev.slice(-119), { t, price: Number(p) }])
  }, [symbols, status?.price])

  /* ---------- backtest derived data ---------- */
  const btTrades = backtest?.trades ?? []

  const btCurve = useMemo(() => {
    if (!backtest) return []
    const start = Number(backtest.initial_equity ?? 10000)
    let eq = start
    let peak = start
    const out = [{ n: 0, equity: +start.toFixed(2), dd: 0 }]
    btTrades.forEach((t, i) => {
      eq += Number(t.net_pnl || 0)
      peak = Math.max(peak, eq)
      out.push({ n: i + 1, equity: +eq.toFixed(2), dd: +(((eq - peak) / peak) * 100).toFixed(2) })
    })
    return out
  }, [backtest, btTrades])

  const btPnlBars = useMemo(
    () => btTrades.map((t, i) => ({ n: i + 1, pnl: Number(t.net_pnl || 0) })),
    [btTrades]
  )

  const btReasons = useMemo(() => [...new Set(btTrades.map((t) => t.exit_reason).filter(Boolean))], [btTrades])

  const btRows = useMemo(() => {
    let rows = btTrades.map((t, i) => ({ ...t, _i: i + 1 }))
    if (btSide !== 'all') rows = rows.filter((t) => t.side === btSide)
    if (btResult === 'win') rows = rows.filter((t) => Number(t.net_pnl) > 0)
    if (btResult === 'loss') rows = rows.filter((t) => Number(t.net_pnl) <= 0)
    if (btReason !== 'all') rows = rows.filter((t) => t.exit_reason === btReason)
    if (btSort === 'best') rows.sort((a, b) => b.net_pnl - a.net_pnl)
    if (btSort === 'worst') rows.sort((a, b) => a.net_pnl - b.net_pnl)
    if (btSort === 'latest') rows.sort((a, b) => b._i - a._i)
    return rows
  }, [btTrades, btSide, btResult, btReason, btSort])

  const clearBtFilters = () => { setBtSide('all'); setBtResult('all'); setBtReason('all'); setBtSort('order') }

  /* ---------- signal history derived data ---------- */
  const sigStatuses = useMemo(
    () => [...new Set(signals.map((s) => s.status).filter(Boolean))],
    [signals]
  )

  const signalRows = useMemo(() => {
    let rows = signals.map((s, i) => ({ ...s, _i: i }))
    if (sigStatus !== 'all') rows = rows.filter((s) => s.status === sigStatus)
    if (sigDir !== 'all') rows = rows.filter((s) => String(s.direction).toUpperCase() === sigDir)
    if (sigSearch.trim()) {
      const q = sigSearch.trim().toLowerCase()
      rows = rows.filter((s) =>
        String(s.reason ?? '').toLowerCase().includes(q) ||
        String(s.setup_type ?? '').toLowerCase().includes(q)
      )
    }
    if (sigSort === 'oldest') rows.sort((a, b) => (a.created_ts || 0) - (b.created_ts || 0))
    else if (sigSort === 'best_r') rows.sort((a, b) => (b.realized_r ?? -999) - (a.realized_r ?? -999))
    else rows.sort((a, b) => (b.created_ts || 0) - (a.created_ts || 0))
    return rows
  }, [signals, sigStatus, sigDir, sigSearch, sigSort])

  const signalRBars = useMemo(
    () => signalRows
      .filter((s) => s.realized_r !== null && s.realized_r !== undefined && ['TP1_HIT', 'TP2_HIT', 'SL_HIT'].includes(s.status))
      .slice()
      .reverse()
      .map((s, i) => ({ n: i + 1, r: Number(s.realized_r) })),
    [signalRows]
  )

  const clearSigFilters = () => { setSigStatus('all'); setSigDir('all'); setSigSearch(''); setSigSort('latest') }

  return (
    <div className="min-h-screen bg-[var(--paper)] text-[var(--ink)] font-sans">
      <div className="h-[3px] bg-[var(--brass)]" />
      <header className="bg-white border-b border-[var(--line)] sticky top-0 z-30">
        <div className="max-w-[1420px] mx-auto px-3 sm:px-6 py-2.5 sm:py-0 sm:h-[56px] flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2.5 sm:gap-3">
              <div className="w-7 h-7 bg-[var(--ink)] text-white grid place-items-center font-mono text-[13px] font-medium shrink-0">₿</div>
              <div>
                <div className="flex items-center gap-2">
                  <span className="font-display text-[15px] sm:text-[17px] font-medium leading-none tracking-tight">Complete Trade Auto</span>
                  <span className="font-mono text-[9px] uppercase tracking-wider px-1.5 py-0.5 bg-amber-100 text-amber-900 border border-amber-300">Phase 1 · Signal Only</span>
                </div>
                <div className="font-mono text-[9px] sm:text-[10px] tracking-[0.12em] text-[var(--muted)] uppercase mt-0.5">BTCUSD SMC Engine · Telegram Alerts · Execution Disabled</div>
              </div>
            </div>
            <div className="flex sm:hidden items-center gap-1.5 font-mono text-[10px]">
              <span className={`w-2 h-2 rounded-full animate-pulse border ${wsOk ? 'bg-[#1A9E63]' : 'bg-amber-500'}`} />
              <span className="text-[var(--muted)]">{wsOk ? 'Live' : 'Connecting…'}</span>
            </div>
          </div>

          <div className="flex items-center gap-2 w-full sm:w-auto">
            <div className="hidden sm:flex items-center gap-2 font-mono text-xs mr-2">
              <span className={`w-2 h-2 rounded-full animate-pulse border ${wsOk ? 'bg-[#1A9E63]' : 'bg-amber-500'}`} />
              <span>{wsOk ? 'Connected' : 'Waking Server…'}</span>
            </div>
            <button onClick={scanNow} disabled={scanning} className="flex-1 sm:flex-none text-center bg-[var(--ink)] text-white font-mono text-[10px] sm:text-[11px] tracking-wider uppercase px-3 sm:px-4 py-2 hover:bg-black disabled:opacity-50 active:scale-95 transition-all whitespace-nowrap cursor-pointer">
              {scanning ? 'Scanning…' : 'Scan SMC Now'}
            </button>
            <button onClick={sendTestTelegram} disabled={testingTg} className="flex-1 sm:flex-none text-center bg-sky-600 text-white font-mono text-[10px] sm:text-[11px] tracking-wider uppercase px-3 sm:px-4 py-2 hover:bg-sky-700 disabled:opacity-50 active:scale-95 transition-all whitespace-nowrap cursor-pointer">
              {testingTg ? 'Sending…' : 'Test Telegram'}
            </button>
          </div>
        </div>
      </header>

      <main className="max-w-[1420px] mx-auto px-3 sm:px-6 py-4 sm:py-6 space-y-4 sm:space-y-6">
        {(err || notice) && (
          <div className={`p-3 font-mono text-xs border ${err || !notice?.ok ? 'bg-amber-50 text-amber-900 border-amber-300' : 'bg-emerald-50 text-emerald-800 border-emerald-300'}`}>
            {err || notice?.text}
          </div>
        )}

        {/* Top Signal, Balance & Performance Status Banner */}
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3 sm:gap-4">
          <div className="bg-white border border-[var(--line)] p-4">
            <div className="font-mono text-[10px] uppercase text-[var(--muted)] tracking-widest">Active Signal Status</div>
            {activeSignal ? (
              <div className="mt-1.5 space-y-1">
                <div className="flex items-center gap-2">
                  <span className={`font-display text-xl font-semibold ${activeSignal.direction === 'LONG' ? 'text-[#1A9E63]' : 'text-red-600'}`}>
                    {activeSignal.direction === 'LONG' ? '🟢 LONG' : '🔴 SHORT'}
                  </span>
                  <span className={`font-mono text-[10px] px-1.5 py-0.5 border ${statusBadgeClass(activeSignal.status)}`}>
                    {activeSignal.status}
                  </span>
                </div>
                <div className="font-mono text-[11px] text-[var(--muted)]">
                  Entry ${Number(activeSignal.entry_price).toLocaleString()} · RR 1:{activeSignal.rr_ratio}
                </div>
              </div>
            ) : (
              <div className="mt-2">
                <span className="font-mono text-xs px-2 py-1 bg-slate-100 text-slate-700 border border-slate-300 inline-block">
                  SCANNING (No Active Signal)
                </span>
                <div className="font-mono text-[11px] text-[var(--muted)] mt-1.5 break-words">
                  {status?.smc?.reason || 'Awaiting HTF Bias + Sweep + 15m CHoCH/BOS'}
                </div>
              </div>
            )}
          </div>

          <div className="bg-white border border-[var(--line)] p-4">
            <div className="flex items-center justify-between">
              <div className="font-mono text-[10px] uppercase text-[var(--muted)] tracking-widest">Current Amount</div>
              {status?.account_balance?.source !== 'delta_live' && !editingBal && (
                <div className="flex items-center gap-2">
                  {manualBal && (
                    <button
                      type="button"
                      onClick={() => {
                        try { localStorage.removeItem('cta_manual_balance_inr') } catch {}
                        setManualBal('')
                      }}
                      className="font-mono text-[10px] underline text-[var(--muted)] hover:text-[var(--ink)] cursor-pointer"
                    >
                      Reset
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => {
                      const envAmt = status?.account_balance?.amount ?? status?.account_balance?.inr ?? ''
                      setBalDraft(manualBal || String(envAmt))
                      setEditingBal(true)
                    }}
                    className="font-mono text-[10px] underline text-[var(--muted)] hover:text-[var(--ink)] cursor-pointer"
                  >
                    Edit
                  </button>
                </div>
              )}
            </div>
            {status?.account_balance?.source === 'delta_live' ? (
              <>
                <div className="font-display text-2xl mt-1">${Number(status.account_balance.usd ?? 0).toFixed(4)}</div>
                <div className="font-mono text-[11px] text-[var(--muted)] mt-1">
                  ≈ ₹{Number(status.account_balance.inr ?? 0).toFixed(2)} INR · Live Delta
                </div>
              </>
            ) : editingBal ? (
              <form
                className="mt-2 flex items-center gap-1.5"
                onSubmit={(e) => {
                  e.preventDefault()
                  try { localStorage.setItem('cta_manual_balance_inr', balDraft.trim()) } catch {}
                  setManualBal(balDraft.trim())
                  setEditingBal(false)
                }}
              >
                <input
                  value={balDraft}
                  onChange={(e) => setBalDraft(e.target.value)}
                  placeholder="Amount e.g. 1000"
                  className="w-full border border-[var(--line)] px-2 py-1 font-mono text-xs"
                />
                <button type="submit" className="bg-[var(--ink)] text-white font-mono text-[10px] px-2 py-1 cursor-pointer">Save</button>
              </form>
            ) : (
              <>
                <div className="font-display text-2xl mt-1">
                  {manualBal
                    ? `${status?.account_balance?.currency === 'USD' ? '$' : '₹'}${Number(manualBal).toLocaleString(undefined, { maximumFractionDigits: 2 })}`
                    : status?.account_balance?.amount > 0
                    ? `${status?.account_balance?.currency === 'USD' ? '$' : '₹'}${Number(status.account_balance.amount).toLocaleString(undefined, { maximumFractionDigits: 2 })}`
                    : '₹1,000'}
                </div>
                <div className="font-mono text-[11px] text-[var(--muted)] mt-1">
                  {manualBal ? 'Custom Override' : `Env MANUAL_AMOUNT (${status?.account_balance?.currency || 'INR'})`}
                </div>
              </>
            )}
          </div>

          <div className="bg-white border border-[var(--line)] p-4">
            <div className="font-mono text-[10px] uppercase text-[var(--muted)] tracking-widest">Win Rate &amp; Signals</div>
            <div className="font-display text-2xl mt-1">{Number(stats.win_rate_pct ?? 0).toFixed(1)}%</div>
            <div className="font-mono text-[11px] text-[var(--muted)] mt-1">
              {stats.wins ?? 0}W / {stats.losses ?? 0}L · {stats.total_signals ?? 0} total ({stats.expired_or_invalidated ?? 0} exp)
            </div>
          </div>

          <div className="bg-white border border-[var(--line)] p-4">
            <div className="font-mono text-[10px] uppercase text-[var(--muted)] tracking-widest">Avg RR &amp; Max Drawdown</div>
            <div className={`font-display text-2xl mt-1 ${(stats.net_r ?? 0) >= 0 ? 'text-[#1A9E63]' : 'text-red-600'}`}>
              {(stats.net_r ?? 0) >= 0 ? '+' : ''}{Number(stats.net_r ?? 0).toFixed(2)}R
            </div>
            <div className="font-mono text-[11px] text-[var(--muted)] mt-1">
              Avg: {Number(stats.average_rr ?? 0).toFixed(2)}R · Max DD: {Number(stats.max_drawdown_r ?? 0).toFixed(2)}R
            </div>
          </div>

          <div className="bg-white border border-[var(--line)] p-4">
            <div className="font-mono text-[10px] uppercase text-[var(--muted)] tracking-widest">BTC Perpetual (Read-Only)</div>
            <div className="font-display text-2xl mt-1">${Number(btcPrice).toLocaleString()}</div>
            <div className="font-mono text-[11px] text-[var(--muted)] mt-1">
              Bias: <b>{status?.smc?.htf_bias ?? 'SCANNING'}</b> · Session: {status?.smc?.session ?? 'UTC'}
            </div>
          </div>
        </div>

        {/* Latest Signal Detail & SMC Pipeline */}
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
          <div className="bg-white border border-[var(--line)] p-5 space-y-4">
            <div className="flex justify-between items-center border-b border-[var(--line)] pb-3">
              <h2 className="font-display text-lg font-medium">{activeSignal ? 'Active Signal' : 'Latest Signal'}</h2>
              <span className="font-mono text-xs text-[var(--muted)]">Manual Execution Only (Phase 1)</span>
            </div>
            {!latestSignal ? (
              <div className="py-10 text-center font-mono text-xs text-[var(--muted)]">
                No signals generated yet. Engine evaluates BTCUSD every 60s on 15m/1h/4h structure.
              </div>
            ) : (
              <div className="space-y-2.5 font-mono text-xs">
                <div className="flex justify-between items-center bg-[var(--paper)] p-3 border border-[var(--line)]">
                  <span>Direction / Status:</span>
                  <div className="flex items-center gap-2">
                    <b className={latestSignal.direction === 'LONG' ? 'text-[#1A9E63]' : 'text-red-600'}>
                      {latestSignal.direction} ({latestSignal.timeframe || '15m'})
                    </b>
                    <span className={`px-2 py-0.5 text-[10px] border ${statusBadgeClass(latestSignal.status)}`}>{latestSignal.status}</span>
                  </div>
                </div>
                <div className="grid grid-cols-2 gap-2.5">
                  <div className="bg-[var(--paper)] p-3 border border-[var(--line)] flex justify-between">
                    <span>Entry:</span>
                    <b>${Number(latestSignal.entry_price).toLocaleString()}</b>
                  </div>
                  <div className="bg-[var(--paper)] p-3 border border-[var(--line)] flex justify-between">
                    <span>Stop Loss:</span>
                    <b className="text-red-600">${Number(latestSignal.stop_loss).toLocaleString()}</b>
                  </div>
                  <div className="bg-[var(--paper)] p-3 border border-[var(--line)] flex justify-between">
                    <span>TP1 (1:{latestSignal.rr_ratio}):</span>
                    <b className="text-[#1A9E63]">${Number(latestSignal.tp1).toLocaleString()}</b>
                  </div>
                  <div className="bg-[var(--paper)] p-3 border border-[var(--line)] flex justify-between">
                    <span>TP2 (1:{latestSignal.rr_tp2 ?? latestSignal.rr_ratio}):</span>
                    <b className="text-[#1A9E63]">${Number(latestSignal.tp2).toLocaleString()}</b>
                  </div>
                </div>
                {Array.isArray(latestSignal.entry_zone) && (
                  <div className="flex justify-between bg-[var(--paper)] p-3 border border-[var(--line)]">
                    <span>Entry Zone Range:</span>
                    <b>${Number(latestSignal.entry_zone[0]).toLocaleString()} – ${Number(latestSignal.entry_zone[1]).toLocaleString()}</b>
                  </div>
                )}
                <div className="bg-[var(--paper)] p-3 border border-[var(--line)]">
                  <div className="text-[10px] uppercase text-[var(--muted)]">Reason &amp; Timestamp</div>
                  <div className="mt-1 font-medium text-[var(--ink)]">{latestSignal.reason}</div>
                  <div className="mt-1 text-[10px] text-[var(--muted)]">{latestSignal.created_iso} · ID: {latestSignal.id}</div>
                </div>
              </div>
            )}
          </div>

          <div className="bg-white border border-[var(--line)] p-5 space-y-4">
            <div className="flex justify-between items-center border-b border-[var(--line)] pb-3">
              <h2 className="font-display text-lg font-medium">SMC Signal Rules &amp; Guardrails</h2>
              <span className="font-mono text-xs text-[var(--muted)]">EXECUTION_ENABLED = false</span>
            </div>
            <div className="space-y-2 font-mono text-xs">
              <div className="p-3 bg-[var(--paper)] border border-[var(--line)] flex justify-between gap-2">
                <span>1. HTF Bias (4H/1H + EMA 9/21):</span>
                <b>{status?.smc?.htf_bias ?? 'SCANNING'}</b>
              </div>
              <div className="p-3 bg-[var(--paper)] border border-[var(--line)] flex justify-between gap-2">
                <span>2-4. Setup Pipeline:</span>
                <b>BSL/SSL Sweep → 15m CHoCH/BOS → FVG / OB</b>
              </div>
              <div className="p-3 bg-[var(--paper)] border border-[var(--line)] flex justify-between gap-2">
                <span>Sessions &amp; News Filter:</span>
                <b>London 07-10 · NY 12:30-16 UTC · NFP/CPI Guard</b>
              </div>
              <div className="p-3 bg-[var(--paper)] border border-[var(--line)] flex justify-between gap-2">
                <span>Telegram &amp; Signal Lifecycle:</span>
                <b>{status?.telegram_configured ? 'Bot Ready' : 'Set Token in .env'} · Min 1:{cfg?.smc?.min_rr_ratio ?? 2} RR</b>
              </div>
            </div>
          </div>
        </div>

        {/* TradingView Advanced Real-Time Chart */}
        <TradingViewChart defaultSymbol="BINANCE:BTCUSDT" />

        {/* Live charts */}
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4 sm:gap-6">
          <ChartCard
            title="BTC price (this session)"
            subtitle="Updates automatically via read-only Delta feed"
            empty={priceHistory.length < 2 ? 'Collecting price data. Make sure the server is running.' : null}
          >
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={priceHistory} margin={{ top: 5, right: 10, left: 0, bottom: 0 }}>
                <CartesianGrid stroke={GRID} strokeDasharray="3 3" />
                <XAxis dataKey="t" tick={AXIS} minTickGap={40} />
                <YAxis domain={['auto', 'auto']} tick={AXIS} width={70} tickFormatter={(v) => v.toLocaleString()} />
                <Tooltip contentStyle={TIP} formatter={(v) => [money(v), 'Price']} />
                {activeSignal?.entry_price && (
                  <ReferenceLine y={Number(activeSignal.entry_price)} stroke={INK} strokeDasharray="4 4" label={{ value: 'Entry', ...AXIS, position: 'insideTopRight' }} />
                )}
                <Line type="monotone" dataKey="price" stroke={INK} strokeWidth={1.5} dot={false} isAnimationActive={false} />
              </LineChart>
            </ResponsiveContainer>
          </ChartCard>

          <ChartCard
            title="Outcome (R-Multiple per closed signal)"
            subtitle="Resolved TP1/TP2 wins and SL losses"
            empty={signalRBars.length === 0 ? 'No closed signals with an R outcome yet.' : null}
          >
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={signalRBars} margin={{ top: 5, right: 10, left: 0, bottom: 0 }}>
                <CartesianGrid stroke={GRID} strokeDasharray="3 3" />
                <XAxis dataKey="n" tick={AXIS} />
                <YAxis tick={AXIS} width={45} tickFormatter={(v) => `${v}R`} />
                <Tooltip contentStyle={TIP} formatter={(v) => [`${v}R`, 'Outcome']} labelFormatter={(l) => `Signal ${l}`} />
                <ReferenceLine y={0} stroke={INK} />
                <Bar dataKey="r" isAnimationActive={false}>
                  {signalRBars.map((d, i) => <Cell key={i} fill={d.r >= 0 ? GREEN : RED} />)}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </ChartCard>
        </div>

        {/* Google Gemini AI Market Analyst Card */}
        <AIAnalystCard />

        {/* Signal History Table */}
        <div className="bg-white border border-[var(--line)] p-5 space-y-3">
          <div className="flex justify-between items-center border-b border-[var(--line)] pb-3">
            <h2 className="font-display text-lg font-medium">Signal History &amp; Outcomes (File + MongoDB Persisted)</h2>
            <span className="font-mono text-xs text-[var(--muted)]">Live /signals</span>
          </div>

          <FilterBar
            shown={signalRows.length}
            total={signals.length}
            onClear={clearSigFilters}
            onExport={() => downloadCSV('smc-signals.csv', signalRows.map(({ _i, ...r }) => r))}
          >
            <Select label="Status" value={sigStatus} onChange={setSigStatus} options={[
              { value: 'all', label: 'All' }, ...sigStatuses.map((s) => ({ value: s, label: s })),
            ]} />
            <Select label="Direction" value={sigDir} onChange={setSigDir} options={[
              { value: 'all', label: 'All' }, { value: 'LONG', label: 'LONG' }, { value: 'SHORT', label: 'SHORT' },
            ]} />
            <label className="flex flex-col gap-1 font-mono text-[10px] uppercase tracking-widest text-[var(--muted)]">
              Search
              <input
                value={sigSearch}
                onChange={(e) => setSigSearch(e.target.value)}
                placeholder="Reason / setup"
                className="bg-white border border-[var(--line)] text-[var(--ink)] normal-case tracking-normal text-xs px-2 py-1.5 w-[150px]"
              />
            </label>
            <Select label="Sort" value={sigSort} onChange={setSigSort} options={[
              { value: 'latest', label: 'Latest first' },
              { value: 'oldest', label: 'Oldest first' },
              { value: 'best_r', label: 'Best R' },
            ]} />
          </FilterBar>

          <div className="overflow-x-auto max-h-[340px] overflow-y-auto font-mono text-xs border border-[var(--line)]">
            <table className="w-full text-left min-w-[760px]">
              <thead className="bg-[var(--paper)] border-b border-[var(--line)] text-[var(--muted)] text-[10px] uppercase tracking-widest sticky top-0">
                <tr>
                  <th className="p-2">Status</th>
                  <th className="p-2">Time (UTC)</th>
                  <th className="p-2">Dir</th>
                  <th className="p-2">Entry</th>
                  <th className="p-2">SL</th>
                  <th className="p-2">TP1 / TP2</th>
                  <th className="p-2">RR</th>
                  <th className="p-2">Outcome</th>
                  <th className="p-2">Reason</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--line)]">
                {signals.length === 0 && <tr><td colSpan={9} className="p-4 text-center text-[var(--muted)]">No SMC signals logged yet.</td></tr>}
                {signals.length > 0 && signalRows.length === 0 && <tr><td colSpan={9} className="p-4 text-center text-[var(--muted)]">No signals match these filters.</td></tr>}
                {signalRows.map((s) => (
                  <tr key={s.id || s._i} className="hover:bg-[var(--paper)]">
                    <td className="p-2">
                      <span className={`px-1.5 py-0.5 border text-[10px] font-medium ${statusBadgeClass(s.status)}`}>{s.status}</span>
                    </td>
                    <td className="p-2 text-[11px] text-[var(--muted)]">{s.created_iso ? s.created_iso.slice(0, 16).replace('T', ' ') : '-'}</td>
                    <td className={`p-2 font-semibold ${s.direction === 'LONG' ? 'text-[#1A9E63]' : 'text-red-600'}`}>{s.direction}</td>
                    <td className="p-2">${Number(s.entry_price || 0).toLocaleString()}</td>
                    <td className="p-2 text-red-600">${Number(s.stop_loss || 0).toLocaleString()}</td>
                    <td className="p-2 text-[#1A9E63]">${Number(s.tp1 || 0).toLocaleString()} / ${Number(s.tp2 || 0).toLocaleString()}</td>
                    <td className="p-2">1:{s.rr_ratio}</td>
                    <td className={`p-2 font-medium ${(s.realized_r ?? 0) > 0 ? 'text-[#1A9E63]' : (s.realized_r ?? 0) < 0 ? 'text-red-600' : 'text-[var(--muted)]'}`}>
                      {s.realized_r !== null && s.realized_r !== undefined ? `${s.realized_r >= 0 ? '+' : ''}${s.realized_r}R` : '-'}
                    </td>
                    <td className="p-2 text-[11px]">{s.reason}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>

        {/* Backtest Section */}
        <div className="bg-white border border-[var(--line)] p-5 space-y-4">
          <div className="flex justify-between items-center border-b border-[var(--line)] pb-3">
            <div>
              <h2 className="font-display text-lg font-medium">SMC Historical Validation (Read-Only Backtest)</h2>
              <p className="font-mono text-xs text-[var(--muted)] mt-0.5">Evaluates the SMC strategy rules over historical Delta BTCUSD candles.</p>
            </div>
            <button onClick={runBacktest} disabled={loadingBt} className="bg-[var(--ink)] text-white font-mono text-xs uppercase tracking-widest px-4 py-2 hover:bg-black disabled:opacity-50 cursor-pointer">
              {loadingBt ? 'Running…' : 'Run Backtest'}
            </button>
          </div>

          {!backtest ? (
            <div className="py-8 text-center font-mono text-xs text-[var(--muted)]">Click "Run Backtest" to evaluate historical SMC performance.</div>
          ) : (
            <div className="space-y-5 font-mono text-xs">
              <div className="grid grid-cols-2 md:grid-cols-6 gap-3">
                <div className="bg-[var(--paper)] p-3 border border-[var(--line)]">
                  <div className="text-[var(--muted)] uppercase">Net PnL</div>
                  <div className={`text-base font-medium mt-1 ${backtest.net_pnl >= 0 ? 'text-[#1A9E63]' : 'text-red-600'}`}>${backtest.net_pnl} ({backtest.return_pct}%)</div>
                </div>
                <div className="bg-[var(--paper)] p-3 border border-[var(--line)]">
                  <div className="text-[var(--muted)] uppercase">Win Rate</div>
                  <div className="text-base font-medium mt-1">{backtest.win_rate_pct}%</div>
                </div>
                <div className="bg-[var(--paper)] p-3 border border-[var(--line)]">
                  <div className="text-[var(--muted)] uppercase">Profit Factor</div>
                  <div className="text-base font-medium mt-1">{backtest.profit_factor}</div>
                </div>
                <div className="bg-[var(--paper)] p-3 border border-[var(--line)]">
                  <div className="text-[var(--muted)] uppercase">Total Trades</div>
                  <div className="text-base font-medium mt-1">{backtest.total_trades}</div>
                </div>
                <div className="bg-[var(--paper)] p-3 border border-[var(--line)]">
                  <div className="text-[var(--muted)] uppercase">Max Drawdown</div>
                  <div className="text-base font-medium mt-1 text-red-600">{backtest.max_drawdown_pct}%</div>
                </div>
                <div className="bg-[var(--paper)] p-3 border border-[var(--line)]">
                  <div className="text-[var(--muted)] uppercase">Final Equity</div>
                  <div className="text-base font-medium mt-1">${backtest.final_equity}</div>
                </div>
              </div>

              {btTrades.length > 0 && (
                <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
                  <ChartCard title="Equity curve" subtitle="Simulated value after each signal">
                    <ResponsiveContainer width="100%" height="100%">
                      <AreaChart data={btCurve} margin={{ top: 5, right: 10, left: 0, bottom: 0 }}>
                        <CartesianGrid stroke={GRID} strokeDasharray="3 3" />
                        <XAxis dataKey="n" tick={AXIS} />
                        <YAxis domain={['auto', 'auto']} tick={AXIS} width={60} />
                        <Tooltip contentStyle={TIP} formatter={(v) => [money(v), 'Equity']} labelFormatter={(l) => `After trade ${l}`} />
                        <Area type="monotone" dataKey="equity" stroke={INK} fill={INK} fillOpacity={0.08} strokeWidth={1.5} isAnimationActive={false} />
                      </AreaChart>
                    </ResponsiveContainer>
                  </ChartCard>

                  <ChartCard title="Drawdown" subtitle="Percent below previous equity peak">
                    <ResponsiveContainer width="100%" height="100%">
                      <AreaChart data={btCurve} margin={{ top: 5, right: 10, left: 0, bottom: 0 }}>
                        <CartesianGrid stroke={GRID} strokeDasharray="3 3" />
                        <XAxis dataKey="n" tick={AXIS} />
                        <YAxis tick={AXIS} width={45} tickFormatter={(v) => `${v}%`} />
                        <Tooltip contentStyle={TIP} formatter={(v) => [`${v}%`, 'Drawdown']} labelFormatter={(l) => `After trade ${l}`} />
                        <Area type="monotone" dataKey="dd" stroke={RED} fill={RED} fillOpacity={0.15} strokeWidth={1.5} isAnimationActive={false} />
                      </AreaChart>
                    </ResponsiveContainer>
                  </ChartCard>

                  <ChartCard title="PnL per trade" subtitle="Green = win, red = loss">
                    <ResponsiveContainer width="100%" height="100%">
                      <BarChart data={btPnlBars} margin={{ top: 5, right: 10, left: 0, bottom: 0 }}>
                        <CartesianGrid stroke={GRID} strokeDasharray="3 3" />
                        <XAxis dataKey="n" tick={AXIS} />
                        <YAxis tick={AXIS} width={50} />
                        <Tooltip contentStyle={TIP} formatter={(v) => [money(v), 'PnL']} labelFormatter={(l) => `Trade ${l}`} />
                        <ReferenceLine y={0} stroke={INK} />
                        <Bar dataKey="pnl" isAnimationActive={false}>
                          {btPnlBars.map((d, i) => <Cell key={i} fill={d.pnl >= 0 ? GREEN : RED} />)}
                        </Bar>
                      </BarChart>
                    </ResponsiveContainer>
                  </ChartCard>
                </div>
              )}

              {btTrades.length > 0 && (
                <div className="space-y-3">
                  <FilterBar
                    shown={btRows.length}
                    total={btTrades.length}
                    onClear={clearBtFilters}
                    onExport={() => downloadCSV('backtest-trades.csv', btRows.map(({ _i, ...r }) => ({ trade: _i, ...r })))}
                  >
                    <Select label="Side" value={btSide} onChange={setBtSide} options={[
                      { value: 'all', label: 'All' }, { value: 'long', label: 'Long' }, { value: 'short', label: 'Short' },
                    ]} />
                    <Select label="Result" value={btResult} onChange={setBtResult} options={[
                      { value: 'all', label: 'All' }, { value: 'win', label: 'Wins' }, { value: 'loss', label: 'Losses' },
                    ]} />
                    <Select label="Exit reason" value={btReason} onChange={setBtReason} options={[
                      { value: 'all', label: 'All' }, ...btReasons.map((r) => ({ value: r, label: r })),
                    ]} />
                    <Select label="Sort" value={btSort} onChange={setBtSort} options={[
                      { value: 'order', label: 'Oldest first' }, { value: 'latest', label: 'Latest first' },
                      { value: 'best', label: 'Best PnL' }, { value: 'worst', label: 'Worst PnL' },
                    ]} />
                  </FilterBar>

                  <div className="overflow-x-auto max-h-[360px] overflow-y-auto border border-[var(--line)]">
                    <table className="w-full text-left min-w-[580px]">
                      <thead className="bg-[var(--paper)] border-b border-[var(--line)] text-[var(--muted)] text-[10px] uppercase tracking-widest sticky top-0">
                        <tr><th className="p-2.5">#</th><th className="p-2.5">Side</th><th className="p-2.5">Entry Price</th><th className="p-2.5">Exit Price</th><th className="p-2.5">Exit Reason</th><th className="p-2.5">Net PnL</th></tr>
                      </thead>
                      <tbody className="divide-y divide-[var(--line)]">
                        {btRows.length === 0 && <tr><td colSpan={6} className="p-4 text-center text-[var(--muted)]">No trades match these filters.</td></tr>}
                        {btRows.map((t) => (
                          <tr key={t._i} className="hover:bg-[var(--paper)]">
                            <td className="p-2.5 text-[var(--muted)]">{t._i}</td>
                            <td className="p-2.5"><span className={`px-2 py-0.5 text-[10px] uppercase font-medium ${t.side === 'long' ? 'bg-emerald-100 text-emerald-800' : 'bg-red-100 text-red-800'}`}>{t.side}</span></td>
                            <td className="p-2.5">${Number(t.entry_price).toLocaleString()}</td>
                            <td className="p-2.5">${Number(t.exit_price).toLocaleString()}</td>
                            <td className="p-2.5">{t.exit_reason}</td>
                            <td className={`p-2.5 font-medium ${t.net_pnl >= 0 ? 'text-[#1A9E63]' : 'text-red-600'}`}>${t.net_pnl.toFixed(2)} ({t.return_pct.toFixed(2)}%)</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      </main>
    </div>
  )
}
