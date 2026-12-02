import { useState, useEffect, useCallback, useMemo } from 'react'
import {
  ResponsiveContainer, LineChart, Line, BarChart, Bar, Cell,
  XAxis, YAxis, CartesianGrid, Tooltip, ReferenceLine,
} from 'recharts'
import {
  wsURL,
  getStatus,
  getConfig,
  getSignals,
  getBucketStats,
  scanSignals as apiScanSignals,
  testTelegram as apiTestTelegram,
  runBacktest as apiRunBacktest,
} from './Api.jsx'
import ChartCard from './components/ChartCard.jsx'
import Select from './components/Select.jsx'
import FilterBar from './components/FilterBar.jsx'
import TradingViewChart from './components/TradingViewChart.jsx'
import AIAnalystCard from './components/AIAnalystCard.jsx'
import SignalBlueprintCard from './components/SignalBlueprintCard.jsx'
import BucketStatsPanel from './components/BucketStatsPanel.jsx'
import BacktestPanel from './components/BacktestPanel.jsx'
import { money, fmtR, fmtTimeUTC, statusBadgeClass, downloadCSV } from './utils/formatters.js'

const GREEN = '#13785E'
const RED = '#B93D2B'
const INK = '#0E141E'
const GRID = '#D6DCE6'
const AXIS = { fontSize: 10, fontFamily: 'IBM Plex Mono, monospace', fill: '#5C6B82' }
const TIP = { fontFamily: 'IBM Plex Mono, monospace', fontSize: 11, border: '1px solid #D6DCE6', borderRadius: 0 }

const TABS = [
  { id: 'overview', label: 'Overview & Chart' },
  { id: 'signals', label: 'Signal Ledger' },
  { id: 'buckets', label: 'Bayesian Stats' },
  { id: 'research', label: 'Backtest & AI' },
]

export default function App() {
  const [activeTab, setActiveTab] = useState('overview')
  const [status, setStatus] = useState(null)
  const [cfg, setCfg] = useState(null)
  const [signals, setSignals] = useState([])
  const [bucketData, setBucketData] = useState(null)
  const [backtest, setBacktest] = useState(null)
  const [wsOk, setWsOk] = useState(false)
  const [err, setErr] = useState(null)
  const [notice, setNotice] = useState(null)
  const [scanning, setScanning] = useState(false)
  const [testingTg, setTestingTg] = useState(false)
  const [loadingBt, setLoadingBt] = useState(false)
  const [loadingBuckets, setLoadingBuckets] = useState(false)
  const [priceHistory, setPriceHistory] = useState([])
  const [nowSec, setNowSec] = useState(() => Math.floor(Date.now() / 1000))
  const [manualBal, setManualBal] = useState(() => {
    try { return localStorage.getItem('cta_manual_balance_inr') || '' } catch { return '' }
  })
  const [editingBal, setEditingBal] = useState(false)
  const [balDraft, setBalDraft] = useState('')

  // signal history filters
  const [sigStatus, setSigStatus] = useState('all')
  const [sigDir, setSigDir] = useState('all')
  const [sigSearch, setSigSearch] = useState('')
  const [sigSort, setSigSort] = useState('latest')

  const appendPriceTick = useCallback((price) => {
    if (!price) return
    const t = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })
    setPriceHistory((prev) => [...prev.slice(-119), { t, price: Number(price) }])
  }, [])

  const refreshBuckets = useCallback(async () => {
    setLoadingBuckets(true)
    try {
      const b = await getBucketStats()
      if (b) setBucketData(b)
    } catch {
      // keep existing bucket data if transient error
    } finally {
      setLoadingBuckets(false)
    }
  }, [])

  const fetchAll = useCallback(async () => {
    try {
      const [st, c, sigs, bkt] = await Promise.all([
        getStatus().catch(() => null),
        getConfig().catch(() => null),
        getSignals(100).catch(() => null),
        getBucketStats().catch(() => null),
      ])
      setNowSec(Math.floor(Date.now() / 1000))
      if (st) {
        setStatus(st)
        appendPriceTick(st.price)
      }
      if (c) setCfg(c)
      if (Array.isArray(sigs)) setSignals(sigs)
      if (bkt) setBucketData(bkt)
      setErr(null)
    } catch (e) {
      setErr(String(e))
    }
  }, [appendPriceTick])

  useEffect(() => {
    let active = true
    const run = async () => {
      if (active) await fetchAll()
    }
    const initTimer = setTimeout(run, 0)
    const id = setInterval(run, 15000)
    return () => {
      active = false
      clearTimeout(initTimer)
      clearInterval(id)
    }
  }, [fetchAll])

  // WebSocket live updates
  useEffect(() => {
    let ws
    let retry
    const connect = () => {
      try {
        ws = new WebSocket(wsURL())
        ws.onopen = () => setWsOk(true)
        ws.onclose = () => {
          setWsOk(false)
          retry = setTimeout(connect, 2500)
        }
        ws.onerror = () => {
          try { if (ws) ws.close() } catch { /* noop */ }
        }
        ws.onmessage = (ev) => {
          try {
            const msg = JSON.parse(ev.data)
            if (msg.type === 'init' && msg.status) {
              setStatus(msg.status)
              appendPriceTick(msg.status.price)
            } else if (msg.type === 'signal_update') {
              void fetchAll()
            }
          } catch { /* ignore malformed frame */ }
        }
      } catch {
        retry = setTimeout(connect, 3000)
      }
    }
    connect()
    return () => {
      try { if (ws) ws.close() } catch { /* noop */ }
      clearTimeout(retry)
    }
  }, [fetchAll, appendPriceTick])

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

  const runBacktest = async (params) => {
    setLoadingBt(true)
    setErr(null)
    try {
      const res = await apiRunBacktest(params)
      setBacktest(res)
    } catch (e) {
      setErr(String(e))
    } finally {
      setLoadingBt(false)
    }
  }

  const btcPrice = status?.price || 0
  const activeSignal = status?.active_signal || null
  const latestSignal = activeSignal || status?.latest_signal || signals[0] || null
  const stats = status?.stats || {}
  const diag = status?.diagnostic || {}
  const smcDiag = diag?.smc || status?.smc || null

  const cooldownRem = status?.cooldown_until_ts
    ? Math.max(0, Math.round(Number(status.cooldown_until_ts) - nowSec))
    : 0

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
        String(s.setup_type ?? '').toLowerCase().includes(q) ||
        String(s.session ?? '').toLowerCase().includes(q)
      )
    }
    if (sigSort === 'oldest') rows.sort((a, b) => (a.created_ts || 0) - (b.created_ts || 0))
    else if (sigSort === 'best_r') rows.sort((a, b) => (b.realized_r ?? -999) - (a.realized_r ?? -999))
    else rows.sort((a, b) => (b.created_ts || 0) - (a.created_ts || 0))
    return rows
  }, [signals, sigStatus, sigDir, sigSearch, sigSort])

  const signalRBars = useMemo(
    () =>
      signalRows
        .filter((s) => s.realized_r !== null && s.realized_r !== undefined && ['TP1_HIT', 'TP2_HIT', 'SL_HIT'].includes(s.status))
        .slice()
        .reverse()
        .map((s, i) => ({ n: i + 1, r: Number(s.realized_r) })),
    [signalRows]
  )

  const clearSigFilters = () => {
    setSigStatus('all')
    setSigDir('all')
    setSigSearch('')
    setSigSort('latest')
  }

  const displayAmount = manualBal
    ? Number(manualBal)
    : Number(status?.account_balance?.amount ?? 1000)
  const displayCcy = status?.account_balance?.currency === 'USD' ? '$' : '₹'
  const riskPct = Number(cfg?.smc?.risk_per_trade_pct ?? 0.5)
  const riskPerTradeAmt = (displayAmount * riskPct) / 100

  return (
    <div className="min-h-[100dvh] bg-[var(--paper)] text-[var(--ink)] font-sans">
      <div className="h-[3px] bg-[var(--brass)]" />
      <header className="bg-white border-b border-[var(--line)] sticky top-0 z-30">
        <div className="max-w-[1440px] mx-auto px-3 sm:px-6 py-2.5 lg:py-0 lg:h-[60px] flex flex-col lg:flex-row lg:items-center justify-between gap-2.5">
          <div className="flex items-center justify-between gap-3">
            <div className="flex items-center gap-3">
              <div className="w-8 h-8 bg-[var(--ink)] text-white grid place-items-center font-mono text-xs font-semibold shrink-0">
                BTC
              </div>
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-display text-base sm:text-[18px] font-medium leading-none tracking-tight">
                    Complete Trade Auto
                  </span>
                  <span className="font-mono text-[9px] uppercase tracking-wider px-1.5 py-0.5 bg-[var(--amber-bg)] text-[var(--amber)] border border-[var(--amber)]/35">
                    Phase 1 · Signal Only
                  </span>
                </div>
                <div className="font-mono text-[10px] tracking-[0.1em] text-[var(--muted)] uppercase mt-0.5">
                  Delta {cfg?.delta?.env || 'production'} · {cfg?.signal?.timeframe || '15m'} SMC · Execution Locked
                </div>
              </div>
            </div>

            <div className="flex lg:hidden items-center gap-1.5 font-mono text-[10px]">
              <span className={`w-2 h-2 ${wsOk ? 'bg-[var(--long)]' : 'bg-[var(--amber)]'}`} />
              <span>{wsOk ? 'WS LIVE' : 'SYNCING'}</span>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <div className="hidden lg:flex items-center gap-2 font-mono text-[11px] mr-2 px-2.5 py-1 border border-[var(--line)] bg-[var(--paper)]">
              <span className={`w-2 h-2 ${wsOk ? 'bg-[var(--long)]' : 'bg-[var(--amber)]'}`} />
              <span>{wsOk ? 'WS LIVE' : 'CONNECTING'}</span>
              {status?.seconds_since_last_cycle !== null && status?.seconds_since_last_cycle !== undefined && (
                <span className="text-[var(--muted)]">· {Math.round(status.seconds_since_last_cycle)}s ago</span>
              )}
            </div>
            <button
              type="button"
              onClick={scanNow}
              disabled={scanning}
              className="flex-1 sm:flex-none bg-[var(--ink)] text-white font-mono text-[11px] tracking-wider uppercase px-3.5 py-2 hover:bg-black disabled:opacity-50 active:translate-y-[1px] transition-all whitespace-nowrap cursor-pointer"
            >
              {scanning ? 'Scanning...' : 'Scan SMC Now'}
            </button>
            <button
              type="button"
              onClick={sendTestTelegram}
              disabled={testingTg}
              className="flex-1 sm:flex-none border border-[var(--ink)] bg-white text-[var(--ink)] font-mono text-[11px] tracking-wider uppercase px-3.5 py-2 hover:bg-[var(--paper)] disabled:opacity-50 active:translate-y-[1px] transition-all whitespace-nowrap cursor-pointer"
            >
              {testingTg ? 'Sending...' : 'Test Telegram'}
            </button>
          </div>
        </div>
      </header>

      <main className="max-w-[1440px] mx-auto px-3 sm:px-6 py-4 sm:py-5 space-y-4 sm:space-y-5">
        {(err || notice) && (
          <div
            className={`p-3 font-mono text-xs border flex items-center justify-between gap-3 ${
              err || !notice?.ok
                ? 'bg-[var(--amber-bg)] text-[var(--amber)] border-[var(--amber)]/35'
                : 'bg-[var(--long-bg)] text-[var(--long)] border-[var(--long)]/35'
            }`}
          >
            <span>{err || notice?.text}</span>
            <button
              type="button"
              onClick={() => { setErr(null); setNotice(null) }}
              className="text-[10px] uppercase underline shrink-0 cursor-pointer"
            >
              Dismiss
            </button>
          </div>
        )}

        {/* Always-Visible 5-Card Operational KPI Strip */}
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3">
          <div className="bg-white border border-[var(--line)] p-4">
            <div className="font-mono text-[10px] uppercase text-[var(--muted)] tracking-widest">
              Signal Engine Status
            </div>
            {activeSignal ? (
              <div className="mt-1.5 space-y-1">
                <div className="flex items-center gap-2">
                  <span className={`font-display text-xl font-semibold ${activeSignal.direction === 'LONG' ? 'text-[var(--long)]' : 'text-[var(--short)]'}`}>
                    {activeSignal.direction}
                  </span>
                  <span className={`font-mono text-[10px] px-1.5 py-0.5 border ${statusBadgeClass(activeSignal.status)}`}>
                    {activeSignal.status}
                  </span>
                </div>
                <div className="font-mono text-[11px] text-[var(--muted)]">
                  Entry {money(activeSignal.entry_price)} · 1:{activeSignal.rr_ratio}
                </div>
              </div>
            ) : (
              <div className="mt-2 space-y-1">
                <span className="font-mono text-[11px] px-2 py-0.5 bg-[var(--paper)] text-[var(--ink)] border border-[var(--line)] inline-block">
                  {cooldownRem > 0 ? `COOLDOWN (${Math.ceil(cooldownRem / 60)}m)` : 'SCANNING'}
                </span>
                <div className="font-mono text-[11px] text-[var(--muted)] line-clamp-2">
                  {smcDiag?.reason || 'Awaiting Sweep + CHoCH/BOS + Zone'}
                </div>
              </div>
            )}
          </div>

          <div className="bg-white border border-[var(--line)] p-4">
            <div className="font-mono text-[10px] uppercase text-[var(--muted)] tracking-widest">
              {status?.symbol || 'BTCUSD'} Mark Price
            </div>
            <div className="font-display text-2xl mt-1">
              {btcPrice > 0 ? money(btcPrice) : 'Loading...'}
            </div>
            <div className="font-mono text-[11px] text-[var(--muted)] mt-1 truncate">
              Regime: <b>{diag?.regime || 'SCANNING'}</b> · ADX {Number(diag?.adx ?? 0).toFixed(1)} · Bias {smcDiag?.htf_bias ?? '-'}
            </div>
          </div>

          <div className="bg-white border border-[var(--line)] p-4">
            <div className="font-mono text-[10px] uppercase text-[var(--muted)] tracking-widest">
              Live Win Rate &amp; Net R
            </div>
            <div className="flex items-baseline gap-2 mt-1">
              <span className="font-display text-2xl">{Number(stats.win_rate_pct ?? 0).toFixed(1)}%</span>
              <span className={`font-mono text-xs font-semibold ${(stats.net_r ?? 0) >= 0 ? 'text-[var(--long)]' : 'text-[var(--short)]'}`}>
                {fmtR(stats.net_r ?? 0)}
              </span>
            </div>
            <div className="font-mono text-[11px] text-[var(--muted)] mt-1">
              {stats.wins ?? 0}W / {stats.losses ?? 0}L · {stats.expired_or_invalidated ?? 0} skip · DD {Number(stats.max_drawdown_r ?? 0).toFixed(2)}R
            </div>
          </div>

          <div className="bg-white border border-[var(--line)] p-4">
            <div className="flex items-center justify-between">
              <div className="font-mono text-[10px] uppercase text-[var(--muted)] tracking-widest">Reference Capital</div>
              {status?.account_balance?.source !== 'delta_live' && !editingBal && (
                <div className="flex items-center gap-2">
                  {manualBal && (
                    <button
                      type="button"
                      onClick={() => {
                        try { localStorage.removeItem('cta_manual_balance_inr') } catch { /* noop */ }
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
                      const envAmt = status?.account_balance?.amount ?? ''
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
            {editingBal ? (
              <form
                className="mt-2 flex items-center gap-1.5"
                onSubmit={(e) => {
                  e.preventDefault()
                  try { localStorage.setItem('cta_manual_balance_inr', balDraft.trim()) } catch { /* noop */ }
                  setManualBal(balDraft.trim())
                  setEditingBal(false)
                }}
              >
                <input
                  value={balDraft}
                  onChange={(e) => setBalDraft(e.target.value)}
                  placeholder="Amount"
                  className="w-full border border-[var(--line)] px-2 py-1 font-mono text-xs"
                />
                <button type="submit" className="bg-[var(--ink)] text-white font-mono text-[10px] px-2.5 py-1 cursor-pointer">
                  Save
                </button>
              </form>
            ) : (
              <>
                <div className="font-display text-2xl mt-1">
                  {displayCcy}{displayAmount.toLocaleString(undefined, { maximumFractionDigits: 2 })}
                </div>
                <div className="font-mono text-[11px] text-[var(--muted)] mt-1">
                  {riskPct}%/trade ({displayCcy}{riskPerTradeAmt.toFixed(2)} risk)
                </div>
              </>
            )}
          </div>

          <div className="bg-white border border-[var(--line)] p-4">
            <div className="font-mono text-[10px] uppercase text-[var(--muted)] tracking-widest">
              Execution &amp; Alerts
            </div>
            <div className="flex items-center gap-2 mt-1.5">
              <span className="font-mono text-[11px] font-semibold px-2 py-0.5 border border-[var(--line)] bg-[var(--paper)]">
                {String(cfg?.smc?.entry_order_type || 'market').toUpperCase()}
              </span>
              <span className={`font-mono text-[11px] px-2 py-0.5 border ${
                status?.telegram_configured
                  ? 'bg-[var(--long-bg)] text-[var(--long)] border-[var(--long)]/30'
                  : 'bg-[var(--amber-bg)] text-[var(--amber)] border-[var(--amber)]/35'
              }`}>
                {status?.telegram_configured ? 'TG READY' : 'TG OFF'}
              </span>
            </div>
            <div className="font-mono text-[11px] text-[var(--muted)] mt-1.5">
              TP1 {Number((cfg?.smc?.tp1_fraction ?? 0.5) * 100).toFixed(0)}% · Cost Cap {cfg?.smc?.max_cost_r > 0 ? `${cfg.smc.max_cost_r}R` : 'Off'}
            </div>
          </div>
        </div>

        {/* Workspace Navigation Tabs */}
        <nav className="bg-white border border-[var(--line)] p-1.5 flex flex-wrap gap-1.5" aria-label="Workspace Sections">
          {TABS.map((tab) => (
            <button
              key={tab.id}
              type="button"
              onClick={() => setActiveTab(tab.id)}
              className={`font-mono text-[11px] uppercase tracking-wider px-4 py-2 transition-colors cursor-pointer whitespace-nowrap ${
                activeTab === tab.id
                  ? 'bg-[var(--ink)] text-white'
                  : 'text-[var(--muted)] hover:text-[var(--ink)] hover:bg-[var(--paper)]'
              }`}
            >
              {tab.label}
              {tab.id === 'signals' && signals.length > 0 && ` (${signals.length})`}
            </button>
          ))}
        </nav>

        {/* TAB 1: Overview & Live Charts */}
        {activeTab === 'overview' && (
          <div className="space-y-5">
            <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
              <div className="lg:col-span-7">
                <SignalBlueprintCard
                  signal={latestSignal}
                  isActive={Boolean(activeSignal)}
                  currentPrice={btcPrice}
                  bucketEstimate={status?.bucket_estimate}
                  cfg={cfg}
                  smcDiag={smcDiag}
                />
              </div>

              <div className="lg:col-span-5 bg-white border border-[var(--line)] p-4 sm:p-5 space-y-3">
                <div className="flex justify-between items-center border-b border-[var(--line)] pb-3">
                  <h2 className="font-display text-lg font-medium">SMC Engine Guardrails</h2>
                  <span className="font-mono text-[10px] uppercase text-[var(--muted)]">Read-Only Loop</span>
                </div>
                <div className="space-y-2 font-mono text-xs">
                  <div className="p-2.5 bg-[var(--paper)] border border-[var(--line)] flex justify-between gap-2">
                    <span className="text-[var(--muted)]">HTF Bias (4H / 1H):</span>
                    <b>{smcDiag?.htf_bias ?? 'SCANNING'}</b>
                  </div>
                  <div className="p-2.5 bg-[var(--paper)] border border-[var(--line)] flex justify-between gap-2">
                    <span className="text-[var(--muted)]">Regime &amp; ATR (15m):</span>
                    <b>{diag?.regime || '-'} · ATR {Number(diag?.atr ?? 0).toFixed(1)}</b>
                  </div>
                  <div className="p-2.5 bg-[var(--paper)] border border-[var(--line)] flex justify-between gap-2">
                    <span className="text-[var(--muted)]">Entry Architecture:</span>
                    <b>{cfg?.smc?.entry_order_type === 'limit' ? `Limit Mid (${cfg?.smc?.limit_fill_ticks ?? 1}t)` : 'Market Retest'}</b>
                  </div>
                  <div className="p-2.5 bg-[var(--paper)] border border-[var(--line)] flex justify-between gap-2">
                    <span className="text-[var(--muted)]">Fee Assumptions:</span>
                    <b>{((cfg?.smc?.maker_fee_pct ?? 0.0002) * 100).toFixed(2)}% mkr / {((cfg?.smc?.taker_fee_pct ?? 0.0005) * 100).toFixed(2)}% tkr</b>
                  </div>
                  <div className="p-2.5 bg-[var(--paper)] border border-[var(--line)] flex justify-between gap-2">
                    <span className="text-[var(--muted)]">Sessions (UTC):</span>
                    <b>London 07-10 · NY 12:30-16</b>
                  </div>
                  <div className="p-2.5 bg-[var(--paper)] border border-[var(--line)] flex justify-between gap-2">
                    <span className="text-[var(--muted)]">Targets &amp; Expiry:</span>
                    <b>1:{cfg?.smc?.min_rr_ratio ?? 2} TP1 · {cfg?.smc?.expiry_bars ?? 48}b Expiry</b>
                  </div>
                </div>
              </div>
            </div>

            <TradingViewChart defaultSymbol="BINANCE:BTCUSDT" />

            <div className="grid grid-cols-1 lg:grid-cols-2 gap-4 sm:gap-5">
              <ChartCard
                title="BTC Spot Tape (Session Poll)"
                subtitle="Live mark price captured from /status polling & WebSocket ticks"
                empty={priceHistory.length < 2 ? 'Collecting initial spot ticks from /status...' : null}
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
                title="Live Signal R-Multiples"
                subtitle="Closed TP1 / TP2 / SL signal outcomes"
                empty={signalRBars.length === 0 ? 'No closed live signals with an R outcome recorded yet.' : null}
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
          </div>
        )}

        {/* TAB 2: Full Signal Ledger */}
        {activeTab === 'signals' && (
          <div className="bg-white border border-[var(--line)] p-4 sm:p-5 space-y-4">
            <div className="flex flex-wrap justify-between items-center gap-2 border-b border-[var(--line)] pb-3">
              <div>
                <h2 className="font-display text-lg font-medium">Signal History &amp; Execution Audit Ledger</h2>
                <p className="font-mono text-[11px] text-[var(--muted)] mt-0.5">Persisted to signals.json and MongoDB</p>
              </div>
              <span className="font-mono text-xs text-[var(--muted)]">Endpoint: GET /signals</span>
            </div>

            <FilterBar
              shown={signalRows.length}
              total={signals.length}
              onClear={clearSigFilters}
              onExport={() => downloadCSV('smc-signals.csv', signalRows.map(({ _i, ...r }) => r))}
            >
              <Select
                label="Status"
                value={sigStatus}
                onChange={setSigStatus}
                options={[{ value: 'all', label: 'All' }, ...sigStatuses.map((s) => ({ value: s, label: s }))]}
              />
              <Select
                label="Direction"
                value={sigDir}
                onChange={setSigDir}
                options={[{ value: 'all', label: 'All' }, { value: 'LONG', label: 'LONG' }, { value: 'SHORT', label: 'SHORT' }]}
              />
              <label className="flex flex-col gap-1 font-mono text-[10px] uppercase tracking-widest text-[var(--muted)]">
                Search
                <input
                  value={sigSearch}
                  onChange={(e) => setSigSearch(e.target.value)}
                  placeholder="Setup / session / reason"
                  className="bg-white border border-[var(--line)] text-[var(--ink)] normal-case tracking-normal text-xs px-2 py-1.5 w-[180px]"
                />
              </label>
              <Select
                label="Sort"
                value={sigSort}
                onChange={setSigSort}
                options={[
                  { value: 'latest', label: 'Latest first' },
                  { value: 'oldest', label: 'Oldest first' },
                  { value: 'best_r', label: 'Best R' },
                ]}
              />
            </FilterBar>

            <div className="overflow-x-auto max-h-[540px] overflow-y-auto font-mono text-xs border border-[var(--line)]">
              <table className="w-full text-left min-w-[900px]">
                <thead className="bg-[var(--paper)] border-b border-[var(--line)] text-[var(--muted)] text-[10px] uppercase tracking-widest sticky top-0 z-10">
                  <tr>
                    <th className="p-2.5">Status</th>
                    <th className="p-2.5">Time (UTC)</th>
                    <th className="p-2.5">Dir</th>
                    <th className="p-2.5">Setup · Session</th>
                    <th className="p-2.5">Entry</th>
                    <th className="p-2.5">SL</th>
                    <th className="p-2.5">TP1 / TP2</th>
                    <th className="p-2.5">RR</th>
                    <th className="p-2.5">Net R</th>
                    <th className="p-2.5">Reason</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--line)]">
                  {signals.length === 0 && (
                    <tr><td colSpan={10} className="p-6 text-center text-[var(--muted)]">No SMC signals logged yet.</td></tr>
                  )}
                  {signals.length > 0 && signalRows.length === 0 && (
                    <tr><td colSpan={10} className="p-6 text-center text-[var(--muted)]">No signals match these filters.</td></tr>
                  )}
                  {signalRows.map((s) => (
                    <tr key={s.id || s._i} className="hover:bg-[var(--paper)]/70">
                      <td className="p-2.5">
                        <span className={`px-1.5 py-0.5 border text-[10px] font-medium ${statusBadgeClass(s.status)}`}>{s.status}</span>
                      </td>
                      <td className="p-2.5 text-[11px] text-[var(--muted)] whitespace-nowrap">{fmtTimeUTC(s.created_iso || s.created_ts)}</td>
                      <td className={`p-2.5 font-semibold ${s.direction === 'LONG' ? 'text-[var(--long)]' : 'text-[var(--short)]'}`}>{s.direction}</td>
                      <td className="p-2.5 text-[11px]">{s.setup_type || '-'} · {s.session || '-'}</td>
                      <td className="p-2.5">{money(s.entry_price)}</td>
                      <td className="p-2.5 text-[var(--short)]">{money(s.stop_loss)}</td>
                      <td className="p-2.5 text-[var(--long)] whitespace-nowrap">{money(s.tp1)} / {money(s.tp2)}</td>
                      <td className="p-2.5">1:{s.rr_ratio}</td>
                      <td className={`p-2.5 font-semibold ${Number(s.realized_r ?? 0) > 0 ? 'text-[var(--long)]' : Number(s.realized_r ?? 0) < 0 ? 'text-[var(--short)]' : 'text-[var(--muted)]'}`}>
                        {fmtR(s.realized_r)}
                      </td>
                      <td className="p-2.5 text-[11px] max-w-[260px] truncate" title={s.reason}>{s.reason}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}

        {/* TAB 3: Bayesian Bucket Posteriors */}
        {activeTab === 'buckets' && (
          <BucketStatsPanel
            bucketData={bucketData}
            onRefresh={refreshBuckets}
            loading={loadingBuckets}
          />
        )}

        {/* TAB 4: Backtest & Google Gemini Analyst */}
        {activeTab === 'research' && (
          <div className="space-y-5">
            <BacktestPanel backtest={backtest} loading={loadingBt} onRun={runBacktest} />
            <AIAnalystCard />
          </div>
        )}
      </main>
    </div>
  )
}
