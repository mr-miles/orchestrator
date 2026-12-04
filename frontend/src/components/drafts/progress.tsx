import { useState } from 'react'

/** A progress bar with its words ("4 of 6 parts done") and, on click, what's missing in plain
 * words. */
export function Progress({
  value,
  label,
  missing = [],
  compact = false,
}: {
  value: number
  label?: string
  missing?: string[]
  compact?: boolean
}) {
  const [open, setOpen] = useState(false)
  const pct = Math.round(Math.max(0, Math.min(1, value)) * 100)
  return (
    <div className="space-y-1">
      <div className="flex items-center gap-2">
        <div
          role="progressbar"
          aria-valuenow={pct}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-label={label ?? `${pct}% done`}
          className={`overflow-hidden rounded-full bg-muted ${compact ? 'h-1.5 w-16' : 'h-2 w-40'}`}
        >
          <div className="h-full bg-primary transition-all" style={{ width: `${pct}%` }} />
        </div>
        {!compact && label && (
          <button
            type="button"
            className="text-xs text-muted-foreground hover:underline disabled:no-underline"
            disabled={!missing.length}
            aria-expanded={open}
            onClick={() => setOpen((o) => !o)}
          >
            {label}
            {missing.length > 0 && ' — what’s left?'}
          </button>
        )}
      </div>
      {open && missing.length > 0 && (
        <ul className="ml-4 list-disc text-xs text-muted-foreground">
          {missing.map((m) => (
            <li key={m}>{m}</li>
          ))}
        </ul>
      )}
    </div>
  )
}
