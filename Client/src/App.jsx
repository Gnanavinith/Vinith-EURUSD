import { Suspense, lazy, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  getBucketStats,
  getConfig,
  getSignals,
  getStatus,
  normalizeStatusResponse,
  runBacktest as apiRunBacktest,
  scanSignals as apiScanSignals,
  testTelegram as apiTestTelegram,
  wsURL,
} from './Api.jsx'
import Badge from './components/ui/Badge.jsx'
import Navbar from './components/Navbar.jsx'
import HeroStatusCard from './components/HeroStatusCard.jsx'
import RulesFiltersCard from './components/RulesFiltersCard.jsx'
import StatCard, { MiniSparkline } from './components/ui/StatCard.jsx'
import Toast from './components/ui/Toast.jsx'
import { PanelSkeleton } from './components/ui/Skeleton.jsx'
import { fmtDuration, fmtPct, fmtPips, fmtR, fxPrice } from './utils/formatters.js'

const PerformanceCharts = lazy(() => import('./components/PerformanceCharts.jsx'))
const TradingViewChart = lazy(() => import('./components/TradingViewChart.jsx'))
const SignalLedger = lazy(() => import('./components/SignalLedger.jsx'))
const BucketStatsPanel = lazy(() => import('./components/BucketStatsPanel.jsx'))
const BacktestPanel = lazy(() => import('./components/BacktestPanel.jsx'))
const AIAnalystCard = lazy(() => import('./components/AIAnalystCard.jsx'))

const TABS = [
  { id: 'overview', label: 'Overview', short: 'Overview' },
  { id: 'signals', label: 'Signals', short: 'Signals' },
  { id: 'stats', label: 'Stats', short: 'Stats' },
  { id: 'research', label: 'Backtest & AI', short: 'Backtest' },
]

function getEffectiveTheme(preference) {
  if (preference === 'dark' || preference === 'light') return preference
  if (typeof window !== 'undefined' && window.matchMedia?.('(prefers-color-scheme: dark)').matches) {
    return 'dark'
  }
  return 'light'
}

export default function App() {
  const [activeTab, setActiveTab] = useState('overview')
  const [themePref, setThemePref] = useState(() => {
    try { return localStorage.getItem('cta_theme') || 'auto' } catch { return 'auto' }
  })
  const [status, setStatus] = useState(null)
  const [cfg, setCfg] = useState(null)
  const [signals, setSignals] = useState([])
  const [signalLimit, setSignalLimit] = useState(100)
  const [bucketData, setBucketData] = useState(null)
  const [backtest, setBacktest] = useState(null)
  const [loadingInit, setLoadingInit] = useState(true)
  const [wsState, setWsState] = useState('reconnecting')
  const [lastUpdateTs, setLastUpdateTs] = useState(null)
  const [nowSec, setNowSec] = useState(() => Math.floor(Date.now() / 1000))
  const [err, setErr] = useState(null)
  const [toast, setToast] = useState(null)
  const [scanning, setScanning] = useState(false)
  const [testingTg, setTestingTg] = useState(false)
  const [loadingBt, setLoadingBt] = useState(false)
  const [loadingBuckets, setLoadingBuckets] = useState(false)
  const [priceHistory, setPriceHistory] = useState([])

  const inFlightRef = useRef(false)
  const lastPriceUiAtRef = useRef(0)

  useEffect(() => {
    const root = document.documentElement
    if (themePref === 'light' || themePref === 'dark') {
      root.setAttribute('data-theme', themePref)
    } else {
      root.removeAttribute('data-theme')
    }
    try { localStorage.setItem('cta_theme', themePref) } catch { /* noop */ }
  }, [themePref])

  const effectiveTheme = getEffectiveTheme(themePref)
  const toggleTheme = () => setThemePref(effectiveTheme === 'dark' ? 'light' : 'dark')

  const recordPrice = useCallback((rawPrice) => {
    const num = Number(rawPrice)
    if (!Number.isFinite(num) || num <= 0) return
    const nowMs = Date.now()
    if (nowMs - lastPriceUiAtRef.current < 500) return
    lastPriceUiAtRef.current = nowMs
    setPriceHistory((prev) => {
      if (prev.length >= 2 && prev[prev.length - 1] === num) return prev
      return [...prev.slice(-39), num]
    })
  }, [])

  const fetchAll = useCallback(async (customLimit) => {
    if (inFlightRef.current) return
    inFlightRef.current = true
    const lim = customLimit ?? signalLimit
    try {
      const pStatus = getStatus().then((st) => {
        if (st) {
          const tsNow = Math.floor(Date.now() / 1000)
          setNowSec(tsNow)
          setStatus(st)
          recordPrice(st.price)
          setLastUpdateTs(tsNow)
          setLoadingInit(false)
        }
        return st
      }).catch(() => null)

      const pCfg = getConfig().then((c) => { if (c) setCfg(c); return c }).catch(() => null)
      const pSigs = getSignals(lim).then((sigs) => { if (Array.isArray(sigs)) setSignals(sigs); return sigs }).catch(() => null)

      await Promise.all([pStatus, pCfg, pSigs])
      setErr(null)
    } catch (e) {
      setErr(String(e))
    } finally {
      inFlightRef.current = false
      setLoadingInit(false)
    }
  }, [signalLimit, recordPrice])

  const refreshBuckets = useCallback(async () => {
    setLoadingBuckets(true)
    try {
      const b = await getBucketStats()
      if (b) setBucketData(b)
    } catch {
      setToast({ tone: 'warn', text: 'Failed to refresh Bayesian bucket stats.' })
    } finally {
      setLoadingBuckets(false)
    }
  }, [])

  const handleTabChange = useCallback(
    (tabId) => {
      setActiveTab(tabId)
      if (tabId === 'stats' && !bucketData && !loadingBuckets) {
        void refreshBuckets()
      }
    },
    [bucketData, loadingBuckets, refreshBuckets]
  )

  useEffect(() => {
    let timer = null
    let tickTimer = null

    const startPolling = () => {
      if (timer) clearInterval(timer)
      if (tickTimer) clearInterval(tickTimer)
      timer = setInterval(() => {
        if (!document.hidden) void fetchAll()
      }, 30000)
      tickTimer = setInterval(() => {
        if (!document.hidden) setNowSec(Math.floor(Date.now() / 1000))
      }, 5000)
    }

    const onVisibility = () => {
      if (document.hidden) {
        if (timer) clearInterval(timer)
        if (tickTimer) clearInterval(tickTimer)
      } else {
        void fetchAll()
        startPolling()
      }
    }

    const initId = setTimeout(() => {
      if (!document.hidden) void fetchAll()
    }, 0)
    startPolling()
    document.addEventListener('visibilitychange', onVisibility)

    return () => {
      clearTimeout(initId)
      if (timer) clearInterval(timer)
      if (tickTimer) clearInterval(tickTimer)
      document.removeEventListener('visibilitychange', onVisibility)
    }
  }, [fetchAll])

  useEffect(() => {
    let ws = null
    let retryTimer = null
    let closedByClean = false
    let attempt = 0

    const connect = () => {
      if (document.hidden || closedByClean) {
        setWsState('paused')
        return
      }
      try {
        ws = new WebSocket(wsURL())
        ws.onopen = () => {
          attempt = 0
          setWsState('live')
        }
        ws.onclose = () => {
          if (closedByClean || document.hidden) return
          setWsState('reconnecting')
          const delay = Math.min(30000, 2000 * (2 ** Math.min(attempt, 4)))
          attempt += 1
          retryTimer = setTimeout(connect, delay)
        }
        ws.onerror = () => {
          try { if (ws) ws.close() } catch { /* noop */ }
        }
        ws.onmessage = (ev) => {
          try {
            const msg = JSON.parse(ev.data)
            const tsNow = Math.floor(Date.now() / 1000)
            setNowSec(tsNow)
            setLastUpdateTs(tsNow)
            if (msg.type === 'init' && msg.status) {
              const norm = normalizeStatusResponse(msg.status)
              setStatus(norm)
              recordPrice(norm.price)
            } else if (msg.type === 'signal_update') {
              void fetchAll()
            }
          } catch { /* ignore invalid WS frame */ }
        }
      } catch {
        setWsState('reconnecting')
        const delay = Math.min(30000, 2000 * (2 ** Math.min(attempt, 4)))
        attempt += 1
        retryTimer = setTimeout(connect, delay)
      }
    }

    const onVisibility = () => {
      if (document.hidden) {
        clearTimeout(retryTimer)
        try { if (ws) ws.close() } catch { /* noop */ }
        setWsState('paused')
      } else {
        attempt = 0
        connect()
      }
    }

    const deferId = setTimeout(connect, 150)
    document.addEventListener('visibilitychange', onVisibility)

    return () => {
      closedByClean = true
      clearTimeout(deferId)
      clearTimeout(retryTimer)
      try { if (ws) ws.close() } catch { /* noop */ }
      document.removeEventListener('visibilitychange', onVisibility)
    }
  }, [fetchAll, recordPrice])

  const scanNow = async () => {
    setScanning(true)
    try {
      const res = await apiScanSignals()
      await fetchAll()
      setToast({
        tone: 'ok',
        text: `Scan complete: ${res.action}${res.reason ? ` — ${res.reason}` : ''}`,
      })
    } catch (e) {
      setToast({ tone: 'error', text: String(e) })
    } finally {
      setScanning(false)
    }
  }

  const sendTestTelegram = async () => {
    setTestingTg(true)
    try {
      const res = await apiTestTelegram()
      setToast({
        tone: res.success ? 'ok' : 'warn',
        text: res.success ? 'Telegram test alert delivered.' : `Telegram: ${res.detail}`,
      })
    } catch (e) {
      setToast({ tone: 'error', text: String(e) })
    } finally {
      setTestingTg(false)
    }
  }

  const runBacktest = async (params) => {
    setLoadingBt(true)
    try {
      const res = await apiRunBacktest(params)
      setBacktest(res)
    } catch (e) {
      setToast({ tone: 'error', text: String(e) })
    } finally {
      setLoadingBt(false)
    }
  }

  const loadOlderSignals = () => {
    const nextLim = signalLimit + 100
    setSignalLimit(nextLim)
    void fetchAll(nextLim)
  }

  const fxSpot = Number(status?.price || 0)
  const activeSignal = status?.active_signal || null
  const latestSignal = activeSignal || status?.latest_signal || signals[0] || null
  const stats = status?.stats || {}
  const diag = status?.diagnostic || {}
  const budget = status?.credit_budget || {}

  const cooldownRem = status?.cooldown_until_ts
    ? Math.max(0, Math.round(Number(status.cooldown_until_ts) - nowSec))
    : 0

  const ageSec = lastUpdateTs !== null ? Math.max(0, nowSec - lastUpdateTs) : null
  const connLabel = ageSec !== null && ageSec > 180
    ? `Stale (${fmtDuration(ageSec)})`
    : wsState === 'live'
    ? `Live${ageSec !== null ? ` · ${ageSec}s` : ''}`
    : wsState === 'paused'
    ? 'Paused'
    : 'Reconnecting'
  const connTone = ageSec !== null && ageSec > 180 ? 'warn' : wsState === 'live' ? 'long' : 'info'

  const resolvedCount = Number(stats.resolved_trades ?? (Number(stats.wins ?? 0) + Number(stats.losses ?? 0)))
  const lowSampleWinRate = resolvedCount < 30

  const sparkValues = useMemo(() => {
    if (priceHistory.length >= 2) return priceHistory
    return fxSpot > 0 ? [fxSpot, fxSpot] : []
  }, [priceHistory, fxSpot])

  const creditsUsed = Number(status?.credits_used_today ?? budget.credits_today ?? 0)
  const creditsSafe = Number(status?.credits_safe_cap ?? budget.daily_soft_cap ?? 640)
  const creditsLimit = Number(status?.credits_daily_limit ?? budget.daily_limit ?? 800)

  return (
    <div className="min-h-[100dvh] bg-[var(--bg)] text-[var(--text)] pb-28 md:pb-8">
      <Navbar
        tabs={TABS}
        activeTab={activeTab}
        onTab={handleTabChange}
        counts={{ signals: signals.length }}
        priceText={fxSpot > 0 ? fxPrice(fxSpot) : '—'}
        signalText={activeSignal ? String(activeSignal.status).toUpperCase() : status?.market_open === false ? 'Weekend Closed' : 'Scanning'}
        connTone={connTone}
        connLabel={connLabel}
        onScan={scanNow}
        scanning={scanning}
        onTestTelegram={sendTestTelegram}
        testingTg={testingTg}
        isDark={effectiveTheme === 'dark'}
        onToggleTheme={toggleTheme}
      />

      <main className="max-w-[1280px] mx-auto px-4 pt-4 sm:pt-6 space-y-4 sm:space-y-6">
        {err && (
          <div role="alert" className="rounded-[12px] border border-[var(--short)]/35 bg-[var(--short-bg)] text-[var(--short-text)] p-3 text-[0.875rem] flex items-center justify-between gap-2">
            <span>{err}</span>
            <button type="button" onClick={() => setErr(null)} className="min-h-[44px] px-2 underline text-xs cursor-pointer">
              Dismiss
            </button>
          </div>
        )}

        {activeTab === 'overview' && (
          <div className="space-y-4 sm:space-y-6">
            <HeroStatusCard
              loading={loadingInit && !status}
              activeSignal={activeSignal}
              latestSignal={latestSignal}
              cooldownRem={cooldownRem}
              diag={diag}
              cfg={cfg}
              livePrice={fxSpot}
              nowSec={nowSec}
              bucketEstimate={status?.bucket_estimate}
            />

            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3 sm:gap-4">
              <StatCard
                label="EUR/USD Spot"
                value={fxSpot > 0 ? fxPrice(fxSpot) : '—'}
                sparkline={<MiniSparkline values={sparkValues} />}
                sub={`Bias ${diag?.htf_bias ?? 'SCANNING'} · ${diag?.regime || 'REGIME'} · ${diag?.session || 'SESSION'}`}
              />

              <StatCard
                label="Total Pips & Net R"
                value={status ? fmtPips(stats.total_pips ?? 0, true) : '—'}
                toneClass={(stats.total_pips ?? 0) >= 0 ? 'text-[var(--long-text)]' : 'text-[var(--short-text)]'}
                sub={`Net ${fmtR(stats.net_r ?? 0)} · Avg ${fmtR(stats.average_rr ?? 0)} · Max DD ${Number(stats.max_drawdown_r ?? 0).toFixed(2)}R`}
              />

              <StatCard
                label="Win Rate"
                value={
                  !status ? '—' : lowSampleWinRate ? (
                    <span className="font-sans text-[1rem] font-normal text-[var(--text-muted)]">
                      n={resolvedCount} ({fmtPct(stats.win_rate_pct ?? 0)})
                    </span>
                  ) : (
                    fmtPct(stats.win_rate_pct ?? 0)
                  )
                }
                badge={status && lowSampleWinRate ? <Badge tone="warn">low sample</Badge> : null}
                sub={`${stats.wins ?? 0}W / ${stats.losses ?? 0}L · ${stats.total_signals ?? 0} signals (${stats.expired_or_invalidated ?? 0} exp/inv)`}
              />

              <StatCard
                label="Twelve Data Budget"
                value={`${creditsUsed} / ${creditsSafe}`}
                badge={creditsUsed >= creditsSafe ? <Badge tone="warn">80% cap</Badge> : <Badge tone="long">OK</Badge>}
                sub={`Daily limit ${creditsLimit} · /price calls ${budget.price_calls_today ?? 0}/${budget.daily_price_cap ?? 300}`}
              />
            </div>

            <RulesFiltersCard cfg={cfg} diag={diag} status={status} />

            <Suspense fallback={<PanelSkeleton />}>
              <PerformanceCharts signals={signals} />
            </Suspense>

            <Suspense fallback={<PanelSkeleton height="min-h-[360px]" />}>
              <TradingViewChart
                defaultSymbol="FX:EURUSD"
                activeSignal={activeSignal}
                themeMode={effectiveTheme}
              />
            </Suspense>
          </div>
        )}

        {activeTab === 'signals' && (
          <Suspense fallback={<PanelSkeleton />}>
            <SignalLedger
              signals={signals}
              loading={loadingInit && signals.length === 0}
              onLoadMore={loadOlderSignals}
              hasMore={signals.length >= signalLimit}
            />
          </Suspense>
        )}

        {activeTab === 'stats' && (
          <Suspense fallback={<PanelSkeleton />}>
            <BucketStatsPanel
              bucketData={bucketData}
              onRefresh={refreshBuckets}
              loading={loadingBuckets}
            />
          </Suspense>
        )}

        {activeTab === 'research' && (
          <Suspense fallback={<PanelSkeleton />}>
            <div className="space-y-6">
              <BacktestPanel backtest={backtest} loading={loadingBt} onRun={runBacktest} />
              <AIAnalystCard onNotify={setToast} />
            </div>
          </Suspense>
        )}
      </main>

      <Toast toast={toast} onDismiss={() => setToast(null)} />
    </div>
  )
}
