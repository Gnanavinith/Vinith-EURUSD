import { useEffect } from 'react'

const TONES = {
  ok: 'bg-[var(--long-bg)] text-[var(--long-text)] border-[var(--long)]/35',
  warn: 'bg-[var(--warn-bg)] text-[var(--warn-text)] border-[var(--warn)]/35',
  error: 'bg-[var(--short-bg)] text-[var(--short-text)] border-[var(--short)]/35',
  info: 'bg-[var(--info-bg)] text-[var(--info)] border-[var(--info)]/35',
}

export default function Toast({ toast, onDismiss, duration = 4500 }) {
  useEffect(() => {
    if (!toast) return undefined
    const timer = setTimeout(onDismiss, duration)
    return () => clearTimeout(timer)
  }, [toast, duration, onDismiss])

  if (!toast) return null
  const cls = TONES[toast.tone] || TONES.info

  return (
    <div
      role="status"
      aria-live="polite"
      className="fixed bottom-20 sm:bottom-6 right-4 left-4 sm:left-auto sm:max-w-md z-50"
    >
      <div className={`rounded-[12px] border px-4 py-3 shadow-[var(--shadow-md)] flex items-center justify-between gap-3 text-[0.875rem] font-medium ${cls}`}>
        <span className="leading-snug">{toast.text}</span>
        <button
          type="button"
          onClick={onDismiss}
          aria-label="Dismiss notification"
          className="min-w-[44px] min-h-[44px] -my-2 -mr-2 grid place-items-center text-xs font-semibold underline cursor-pointer shrink-0"
        >
          Close
        </button>
      </div>
    </div>
  )
}
