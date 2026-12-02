import { useId } from 'react'

export default function Tooltip({ text, children, className = '' }) {
  const tipId = useId()
  return (
    <span className={`relative inline-flex items-center group ${className}`}>
      <span tabIndex={0} aria-describedby={tipId} className="inline-flex items-center cursor-help rounded-sm">
        {children}
      </span>
      <span
        id={tipId}
        role="tooltip"
        className="pointer-events-none opacity-0 group-hover:opacity-100 group-focus-within:opacity-100 transition-opacity duration-150 absolute bottom-full left-1/2 -translate-x-1/2 mb-1.5 z-40 w-max max-w-[240px] rounded-[8px] border border-[var(--border)] bg-[var(--text)] text-[var(--bg)] px-2.5 py-1.5 text-[0.75rem] font-normal leading-snug shadow-[var(--shadow-md)] whitespace-normal"
      >
        {text}
      </span>
    </span>
  )
}

export function WarningIcon({ className = 'w-3.5 h-3.5' }) {
  return (
    <svg viewBox="0 0 20 20" fill="currentColor" className={className} aria-hidden="true">
      <path
        fillRule="evenodd"
        d="M8.485 2.495c.673-1.167 2.357-1.167 3.03 0l6.28 10.875c.673 1.167-.17 2.625-1.516 2.625H3.72c-1.347 0-2.189-1.458-1.515-2.625L8.485 2.495ZM10 5a.75.75 0 0 1 .75.75v3.5a.75.75 0 0 1-1.5 0v-3.5A.75.75 0 0 1 10 5Zm0 9a1 1 0 1 0 0-2 1 1 0 0 0 0 2Z"
        clipRule="evenodd"
      />
    </svg>
  )
}

export function IndicatorValue({ label, value, digits = 1, unit = '', unavailableReason }) {
  const isMissing = value === null || value === undefined || Number.isNaN(Number(value)) || Number(value) <= 0
  if (isMissing) {
    return (
      <span className="inline-flex items-center gap-1 font-mono text-[0.875rem] text-[var(--text-muted)]">
        <span>—</span>
        <Tooltip text={unavailableReason ? `indicator data unavailable (${unavailableReason})` : 'indicator data unavailable'}>
          <WarningIcon className="w-3.5 h-3.5 text-[var(--warn-text)]" />
          <span className="sr-only">{label} indicator data unavailable</span>
        </Tooltip>
      </span>
    )
  }
  return (
    <span className="font-mono text-[0.875rem] font-medium tabular-nums text-[var(--text)]">
      {Number(value).toFixed(digits)}{unit}
    </span>
  )
}
