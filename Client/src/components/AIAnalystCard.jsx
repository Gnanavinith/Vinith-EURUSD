import { useState, useEffect } from 'react'
import { getAIAnalysis, generateAIAnalysis } from '../Api.jsx'

export default function AIAnalystCard() {
  const [analysis, setAnalysis] = useState(null)
  const [loading, setLoading] = useState(false)
  const [broadcasting, setBroadcasting] = useState(false)
  const [msgStatus, setMsgStatus] = useState(null)

  useEffect(() => {
    let active = true
    getAIAnalysis()
      .then((res) => {
        if (active && res && res.success && res.analysis) setAnalysis(res.analysis)
      })
      .catch(() => null)
    return () => { active = false }
  }, [])

  const handleRefresh = async () => {
    setLoading(true)
    setMsgStatus(null)
    try {
      const res = await generateAIAnalysis(false)
      if (res && res.success && res.analysis) {
        setAnalysis(res.analysis)
        setMsgStatus({ ok: true, text: 'AI market assessment refreshed.' })
      } else {
        setMsgStatus({ ok: false, text: `AI analysis error: ${res?.error || 'Unknown error'}` })
      }
    } catch (e) {
      setMsgStatus({ ok: false, text: `Error connecting to AI analyst: ${String(e)}` })
    } finally {
      setLoading(false)
    }
  }

  const handleSendToTelegram = async () => {
    setBroadcasting(true)
    setMsgStatus(null)
    try {
      const res = await generateAIAnalysis(true)
      if (res && res.success) {
        if (res.analysis) setAnalysis(res.analysis)
        const tgDetail = res?.dispatch?.details?.telegram
        const isOk = Boolean(res?.dispatch?.telegram)
        setMsgStatus({
          ok: isOk,
          text: isOk
            ? 'Analysis sent to Telegram successfully.'
            : `Telegram status: ${tgDetail || 'Check TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID'}`,
        })
      } else {
        setMsgStatus({ ok: false, text: `Dispatch failed: ${res?.error || 'Unknown error'}` })
      }
    } catch (e) {
      setMsgStatus({ ok: false, text: `Error dispatching message: ${String(e)}` })
    } finally {
      setBroadcasting(false)
    }
  }

  const isBull = analysis?.bias?.includes('BULL')
  const isBear = analysis?.bias?.includes('BEAR')

  const badgeClass = isBull
    ? 'bg-[var(--long-bg)] text-[var(--long)] border-[var(--long)]/35'
    : isBear
    ? 'bg-[var(--short-bg)] text-[var(--short)] border-[var(--short)]/35'
    : 'bg-[var(--amber-bg)] text-[var(--amber)] border-[var(--amber)]/35'

  return (
    <div className="bg-white border border-[var(--line)] p-4 sm:p-5 flex flex-col space-y-4">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 pb-3 border-b border-[var(--line)]">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <span className="w-2 h-2 bg-[var(--brass)] shrink-0" />
            <h2 className="font-display text-base sm:text-lg font-medium">
              Google Gemini Market Intelligence
            </h2>
            <span className="font-mono text-[10px] uppercase tracking-wider bg-[var(--paper)] text-[var(--muted)] px-1.5 py-0.5 border border-[var(--line)]">
              {analysis?.model || 'Advisory Only'}
            </span>
          </div>
          <p className="font-mono text-[11px] text-[var(--muted)] mt-0.5">
            Quantitative regime commentary &amp; tactical risk stance (never places orders)
          </p>
        </div>

        <div className="flex items-center gap-2 shrink-0">
          <button
            type="button"
            onClick={handleRefresh}
            disabled={loading || broadcasting}
            className="border border-[var(--line)] bg-[var(--paper)] text-[var(--ink)] font-mono text-[11px] uppercase tracking-wider px-3 py-1.5 hover:bg-white active:translate-y-[1px] disabled:opacity-50 transition-all cursor-pointer whitespace-nowrap"
          >
            {loading ? 'Analyzing...' : 'Refresh AI'}
          </button>
          <button
            type="button"
            onClick={handleSendToTelegram}
            disabled={loading || broadcasting}
            className="bg-[var(--ink)] text-white font-mono text-[11px] uppercase tracking-wider px-3 py-1.5 hover:bg-black active:translate-y-[1px] disabled:opacity-50 transition-all cursor-pointer whitespace-nowrap"
          >
            {broadcasting ? 'Sending...' : 'Send to Telegram'}
          </button>
        </div>
      </div>

      {msgStatus && (
        <div
          className={`p-2.5 text-xs font-mono border ${
            msgStatus.ok
              ? 'bg-[var(--long-bg)] text-[var(--long)] border-[var(--long)]/35'
              : 'bg-[var(--amber-bg)] text-[var(--amber)] border-[var(--amber)]/35'
          }`}
        >
          {msgStatus.text}
        </div>
      )}

      <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5 sm:gap-3 font-mono text-xs">
        <div className="bg-[var(--paper)] p-3 border border-[var(--line)]">
          <div className="text-[10px] text-[var(--muted)] uppercase tracking-wider">AI Stance / Bias</div>
          <div className="mt-1 flex items-center gap-1.5">
            <span className={`px-2 py-0.5 border text-xs font-semibold uppercase ${badgeClass}`}>
              {analysis?.bias || 'PENDING'}
            </span>
            <span className="text-[11px] text-[var(--muted)]">({analysis?.confidence || '-'})</span>
          </div>
        </div>

        <div className="bg-[var(--paper)] p-3 border border-[var(--line)]">
          <div className="text-[10px] text-[var(--muted)] uppercase tracking-wider">Market Regime</div>
          <div className="font-semibold text-sm mt-1">{analysis?.regime || '-'}</div>
        </div>

        <div className="bg-[var(--paper)] p-3 border border-[var(--line)]">
          <div className="text-[10px] text-[var(--muted)] uppercase tracking-wider">Key Support</div>
          <div className="font-semibold text-sm text-[var(--long)] mt-1">{analysis?.key_support || '-'}</div>
        </div>

        <div className="bg-[var(--paper)] p-3 border border-[var(--line)]">
          <div className="text-[10px] text-[var(--muted)] uppercase tracking-wider">Key Resistance</div>
          <div className="font-semibold text-sm text-[var(--short)] mt-1">{analysis?.key_resistance || '-'}</div>
        </div>
      </div>

      <div className="bg-[var(--paper)] border-l-2 border-[var(--brass)] p-3 sm:p-4 text-xs font-sans">
        <div className="font-mono text-[10px] uppercase tracking-wider text-[var(--muted)] mb-1">
          Executive Summary
        </div>
        <div className="text-[13px] leading-relaxed font-medium text-[var(--ink)]">
          {analysis?.summary || 'Click Refresh AI to evaluate the latest 15m structure and macro posture.'}
        </div>
      </div>

      {analysis?.insights && analysis.insights.length > 0 && (
        <div className="space-y-1.5">
          <div className="font-mono text-[10px] uppercase tracking-wider text-[var(--muted)]">
            Tactical Observations
          </div>
          <ul className="space-y-1.5 font-sans text-xs text-[var(--ink)]">
            {analysis.insights.map((insight, idx) => (
              <li key={idx} className="flex items-start gap-2 bg-[var(--paper)]/50 border border-[var(--line)] p-2.5">
                <span className="font-mono text-[var(--brass)] font-bold shrink-0">0{idx + 1}.</span>
                <span className="leading-snug">{insight}</span>
              </li>
            ))}
          </ul>
        </div>
      )}

      {analysis?.iso_time && (
        <div className="text-right font-mono text-[10px] text-[var(--muted)]">
          Last evaluated: {analysis.iso_time}
        </div>
      )}
    </div>
  )
}
