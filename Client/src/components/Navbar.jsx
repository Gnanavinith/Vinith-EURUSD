import { useEffect, useRef, useState } from 'react'
import { LogoMark, TabIcon } from './ui/icons.jsx'

const DOT = { long: 'var(--long)', warn: 'var(--warn)', info: 'var(--primary)' }

function useDismiss(ref, open, onClose) {
  useEffect(() => {
    if (!open) return undefined
    const onDown = (e) => { if (ref.current && !ref.current.contains(e.target)) onClose() }
    const onKey = (e) => { if (e.key === 'Escape') onClose() }
    document.addEventListener('mousedown', onDown)
    document.addEventListener('touchstart', onDown)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('mousedown', onDown)
      document.removeEventListener('touchstart', onDown)
      document.removeEventListener('keydown', onKey)
    }
  }, [ref, open, onClose])
}

function StatusChip({ tone, label, compact }) {
  const color = DOT[tone] || DOT.info
  return (
    <span
      role="status"
      className="inline-flex items-center gap-2 rounded-full border border-[var(--border)] bg-[var(--surface)] px-2.5 h-8 text-[0.75rem] font-medium text-[var(--text-muted)]"
    >
      <span className="relative flex h-2 w-2">
        <span
          className="absolute inline-flex h-full w-full rounded-full opacity-60 animate-ping motion-reduce:animate-none"
          style={{ background: color }}
        />
        <span className="relative inline-flex h-2 w-2 rounded-full" style={{ background: color }} />
      </span>
      {!compact && <span className="whitespace-nowrap">{label}</span>}
    </span>
  )
}

function SegmentedTabs({ tabs, activeTab, onTab, counts = {}, stacked = false }) {
  const n = tabs.length
  const idx = Math.max(0, tabs.findIndex((t) => t.id === activeTab))
  return (
    <div
      className="relative grid p-1 rounded-[14px] bg-[var(--surface-2)] border border-[var(--border)]"
      style={{ gridTemplateColumns: `repeat(${n}, minmax(0, 1fr))` }}
    >
      <span
        aria-hidden="true"
        className="absolute top-1 bottom-1 left-1 rounded-[10px] bg-[var(--surface)] border border-[var(--border)] shadow-[var(--shadow-sm,0_1px_2px_rgba(0,0,0,0.08))] transition-transform duration-300 ease-out motion-reduce:transition-none"
        style={{ width: `calc((100% - 8px) / ${n})`, transform: `translateX(${idx * 100}%)` }}
      />
      {tabs.map((tab) => {
        const active = tab.id === activeTab
        return (
          <button
            key={tab.id}
            type="button"
            onClick={() => onTab(tab.id)}
            aria-current={active ? 'page' : undefined}
            className={`relative z-10 min-h-[44px] rounded-[10px] px-3 inline-flex items-center justify-center cursor-pointer transition-colors focus-visible:outline-2 focus-visible:outline-[var(--primary)] ${
              stacked ? 'flex-col gap-0.5 text-[0.6875rem]' : 'gap-2 text-[0.875rem]'
            } font-medium ${active ? 'text-[var(--primary)]' : 'text-[var(--text-muted)] hover:text-[var(--text)]'}`}
          >
            <TabIcon id={tab.id} />
            <span className="whitespace-nowrap">{stacked ? tab.short : tab.label}</span>
            {counts[tab.id] > 0 && !stacked && (
              <span className="font-mono tabular-nums text-[0.6875rem] rounded-full px-1.5 bg-[var(--primary)]/12">
                {counts[tab.id]}
              </span>
            )}
          </button>
        )
      })}
    </div>
  )
}

export default function Navbar({
  tabs, activeTab, onTab, counts,
  priceText, signalText, connTone, connLabel,
  onScan, scanning, onTestTelegram, testingTg,
  isDark, onToggleTheme,
}) {
  const [open, setOpen] = useState(false)
  const menuRef = useRef(null)
  const close = () => setOpen(false)
  useDismiss(menuRef, open, close)

  const item =
    'w-full min-h-[44px] text-left rounded-[8px] px-3 text-[0.875rem] font-medium text-[var(--text)] hover:bg-[var(--surface-2)] disabled:opacity-50 cursor-pointer'

  return (
    <>
      <header className="sticky top-0 z-30 border-b border-[var(--border)] bg-[var(--surface)]/80 backdrop-blur-md supports-[backdrop-filter]:bg-[var(--surface)]/70">
        <div className="max-w-[1280px] mx-auto px-4 h-16 grid grid-cols-[1fr_auto] md:grid-cols-[1fr_auto_1fr] items-center gap-3">
          {/* Brand */}
          <div className="flex items-center gap-2.5 min-w-0">
            <LogoMark />
            <div className="min-w-0 leading-tight">
              <div className="hidden lg:block text-[0.9375rem] font-semibold truncate">Complete Trade Auto</div>
              <div className="flex items-center gap-1.5 text-[0.75rem] text-[var(--text-muted)]">
                <span className="md:hidden font-mono tabular-nums font-semibold text-[var(--text)]">{priceText}</span>
                <span className="md:hidden">·</span>
                <span className="truncate">{signalText}</span>
              </div>
            </div>
          </div>

          {/* Center tabs (md+) */}
          <nav aria-label="Dashboard sections" className="hidden md:block">
            <SegmentedTabs tabs={tabs} activeTab={activeTab} onTab={onTab} counts={counts} />
          </nav>

          {/* Right actions */}
          <div className="flex items-center justify-end gap-2" ref={menuRef}>
            <span className="hidden md:inline-flex items-center h-8 rounded-full px-3 bg-[var(--surface-2)] border border-[var(--border)] font-mono tabular-nums text-[0.8125rem] font-semibold">
              {priceText}
            </span>
            <span className="hidden sm:inline-flex"><StatusChip tone={connTone} label={connLabel} /></span>
            <span className="sm:hidden"><StatusChip tone={connTone} label={connLabel} compact /></span>

            <button
              type="button"
              onClick={onScan}
              disabled={scanning}
              className="hidden md:inline-flex min-h-[44px] items-center rounded-[10px] bg-[var(--primary)] text-[var(--primary-fg)] px-4 text-[0.875rem] font-medium hover:opacity-90 disabled:opacity-50 cursor-pointer whitespace-nowrap"
            >
              {scanning ? 'Scanning…' : 'Scan now'}
            </button>

            <div className="relative">
              <button
                type="button"
                onClick={() => setOpen((v) => !v)}
                aria-label="Open menu"
                aria-haspopup="menu"
                aria-expanded={open}
                className="min-w-[44px] min-h-[44px] rounded-[10px] border border-[var(--border)] bg-[var(--surface)] hover:bg-[var(--surface-2)] grid place-items-center cursor-pointer"
              >
                <svg viewBox="0 0 20 20" className="w-5 h-5" fill="currentColor" aria-hidden="true">
                  <circle cx="4" cy="10" r="1.6" /><circle cx="10" cy="10" r="1.6" /><circle cx="16" cy="10" r="1.6" />
                </svg>
              </button>

              {open && (
                <div
                  role="menu"
                  className="absolute right-0 top-12 w-60 rounded-[14px] border border-[var(--border)] bg-[var(--surface)] shadow-[var(--shadow-md)] p-1.5 z-50"
                >
                  <button role="menuitem" type="button" disabled={scanning} onClick={() => { close(); onScan() }} className={`${item} md:hidden`}>
                    {scanning ? 'Scanning…' : 'Scan now'}
                  </button>
                  <button role="menuitem" type="button" disabled={testingTg} onClick={() => { close(); onTestTelegram() }} className={item}>
                    {testingTg ? 'Sending…' : 'Test Telegram'}
                  </button>
                  <button role="menuitem" type="button" onClick={() => { close(); onToggleTheme() }} className={item}>
                    Theme: switch to {isDark ? 'light' : 'dark'}
                  </button>
                  <div className="mt-1 border-t border-[var(--border)] px-3 py-2 text-[0.6875rem] font-medium tracking-wide text-[var(--warn-text)]">
                    SIGNAL ONLY · MANUAL ONLY · EXECUTION LOCKED
                  </div>
                </div>
              )}
            </div>
          </div>
        </div>
      </header>

      {/* Floating bottom bar (below md) */}
      <nav
        aria-label="Mobile navigation"
        className="md:hidden fixed inset-x-3 z-40 bottom-[calc(10px+env(safe-area-inset-bottom))] rounded-[18px] border border-[var(--border)] bg-[var(--surface)]/90 backdrop-blur-md shadow-[var(--shadow-md)]"
      >
        <SegmentedTabs tabs={tabs} activeTab={activeTab} onTab={onTab} stacked />
      </nav>
    </>
  )
}
