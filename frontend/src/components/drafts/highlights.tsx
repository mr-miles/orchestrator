import { useState } from 'react'
import { ArrowDownIcon, ArrowUpIcon, CheckIcon, RotateCcwIcon } from 'lucide-react'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import type { Highlights } from '@/lib/drafts'
import { ago, byWords } from '@/lib/drafts-view'
import { useDrafts } from './context'

/** "Changes since you last looked (N)", with ↑/↓ to step through them and Done. */
export function ChangesBar({
  hl,
  onDone,
  root,
}: {
  hl: Highlights
  onDone: () => void
  root: React.RefObject<HTMLElement | null>
}) {
  const [at, setAt] = useState(-1)
  const targets = [
    ...hl.removed.map((r) => `[data-removed="${CSS.escape(r.block)}"]`),
    ...hl.sections.map((s) => `[data-section="${CSS.escape(s.key)}"]`),
  ]
  const n = targets.length
  if (!n) return null
  const step = (d: number) => {
    const k = (((at + d) % n) + n) % n
    setAt(k)
    const el = root.current?.querySelector<HTMLElement>(targets[k] ?? '')
    el?.scrollIntoView?.({ block: 'center', behavior: 'smooth' })
    el?.focus?.({ preventScroll: true })
  }
  return (
    <div
      role="region"
      aria-label="Changes since you last looked"
      className="sticky top-0 z-10 flex items-center gap-2 rounded-md border bg-background/95 px-3 py-2 text-sm shadow-sm backdrop-blur"
    >
      <span className="font-medium">Changes since you last looked ({n})</span>
      {n > 1 && at >= 0 && (
        <span className="text-xs text-muted-foreground">
          {at + 1} of {n}
        </span>
      )}
      <Button size="icon-xs" variant="ghost" aria-label="Previous change" onClick={() => step(-1)}>
        <ArrowUpIcon />
      </Button>
      <Button size="icon-xs" variant="ghost" aria-label="Next change" onClick={() => step(1)}>
        <ArrowDownIcon />
      </Button>
      <Button size="xs" variant="outline" className="ml-auto" onClick={onDone}>
        <CheckIcon /> Done
      </Button>
    </div>
  )
}

/** Blocks someone else removed since the person last looked: a collapsed stub, with Restore
 * where undo allows it. */
export function RemovedStubs({ hl }: { hl: Highlights }) {
  const { api, me } = useDrafts()
  if (!hl.removed.length) return null
  return (
    <ul className="space-y-2">
      {hl.removed.map((r) => (
        <li
          key={r.change_id}
          data-removed={r.block}
          tabIndex={-1}
          className="flex flex-wrap items-center gap-2 rounded-md border border-dashed px-3 py-2 text-sm text-muted-foreground"
        >
          <span>
            Removed: <span className="font-mono">{r.block}</span> — {r.title}
          </span>
          <span className="text-xs">
            by {byWords([r.by], me)} · {ago(r.at)}
          </span>
          {r.undo.ok && (
            <Button
              size="xs"
              variant="ghost"
              className="ml-auto"
              onClick={() =>
                api.undoChange(r.change_id).then(
                  () => toast.success(`${r.block} is back`),
                  (e: unknown) => toast.error(e instanceof Error ? e.message : String(e)),
                )
              }
            >
              <RotateCcwIcon /> Restore
            </Button>
          )}
        </li>
      ))}
    </ul>
  )
}
