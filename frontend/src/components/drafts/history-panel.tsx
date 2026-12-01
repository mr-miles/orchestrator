import { useCallback, useEffect, useState } from 'react'
import {
  ChevronDownIcon,
  ChevronRightIcon,
  HistoryIcon,
  RotateCcwIcon,
  Undo2Icon,
} from 'lucide-react'
import { toast } from 'sonner'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from '@/components/ui/sheet'
import { Skeleton } from '@/components/ui/skeleton'
import { Switch } from '@/components/ui/switch'
import { actorName, type DiffPart, type HistoryGroup, type HistoryRecord } from '@/lib/drafts'
import { ago, typeLabel } from '@/lib/drafts-view'
import { useDrafts } from './context'

const SECTION_KINDS = new Set(['section_set', 'section_edited', 'section_cleared'])

/** A word diff: removed words struck through, added ones underlined (and announced as such). */
export function DiffText({ diff, className }: { diff: DiffPart[]; className?: string }) {
  return (
    <p className={`text-sm leading-relaxed whitespace-pre-wrap ${className ?? ''}`}>
      {diff.map(([op, t], i) =>
        op === 'eq' ? (
          <span key={i}>{t}</span>
        ) : op === 'del' ? (
          <del
            key={i}
            className="rounded-sm bg-destructive/10 text-destructive line-through decoration-destructive/60"
          >
            <span className="sr-only">removed: </span>
            {t}
          </del>
        ) : (
          <ins
            key={i}
            className="rounded-sm bg-emerald-500/15 text-emerald-800 no-underline dark:text-emerald-300"
          >
            <span className="sr-only">added: </span>
            {t}
          </ins>
        ),
      )}
    </p>
  )
}

/** History (10): changes newest first, grouped by agent turn or editing session, each with a
 * plain summary, its before/after and Undo; a section's entries also Restore that version. */
export function HistorySheet({
  doc,
  section,
  open,
  onOpenChange,
}: {
  doc: string
  section?: string
  open: boolean
  onOpenChange: (v: boolean) => void
}) {
  const [all, setAll] = useState(false)
  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent side="right" className="w-full overflow-y-auto sm:max-w-lg">
        <SheetHeader>
          <SheetTitle>
            History
            {all ? ' — all documents' : ` — ${typeLabel(doc)}${section ? ` › ${section}` : ''}`}
          </SheetTitle>
          <SheetDescription>
            Every change, newest first. Undo makes a new change, so nothing is lost.
          </SheetDescription>
          <label className="flex items-center gap-2 text-xs">
            <Switch checked={all} onCheckedChange={setAll} aria-label="All documents" />
            All documents
          </label>
        </SheetHeader>
        <div className="px-4 pb-6">
          {open && <HistoryList doc={all ? undefined : doc} section={all ? undefined : section} />}
        </div>
      </SheetContent>
    </Sheet>
  )
}

export function HistoryButton({ onClick }: { onClick: () => void }) {
  return (
    <Button variant="ghost" size="xs" onClick={onClick}>
      <HistoryIcon /> History
    </Button>
  )
}

function HistoryList({ doc, section }: { doc?: string; section?: string }) {
  const { api, drafts } = useDrafts()
  const [groups, setGroups] = useState<HistoryGroup[] | null>(null)
  const [next, setNext] = useState<number | null>(null)
  const [error, setError] = useState<string | null>(null)
  const rev = drafts.overview?.rev ?? 0
  const load = useCallback(
    (before?: number) =>
      api.history({ doc, section, beforeRev: before }).then(
        (r) => {
          setGroups((g) => (before !== undefined && g ? [...g, ...r.groups] : r.groups))
          setNext(r.more ? r.next_before_rev : null)
          setError(null)
        },
        (e: unknown) => setError(e instanceof Error ? e.message : String(e)),
      ),
    [api, doc, section],
  )
  // newest first, and fresh whenever the workspace moves on (what can be undone changes too)
  useEffect(() => {
    void load()
  }, [load, rev])
  if (error) return <p className="text-sm text-destructive">{error}</p>
  if (!groups) return <Skeleton className="h-48 w-full" />
  if (!groups.length) return <p className="text-sm text-muted-foreground">No changes yet.</p>
  return (
    <ol className="space-y-3" aria-label="Changes">
      {groups.map((g) => (
        <GroupCard key={`${g.from_rev}-${g.to_rev}`} g={g} doc={doc} />
      ))}
      {next !== null && (
        <li>
          <Button variant="outline" size="sm" onClick={() => void load(next)}>
            Older changes
          </Button>
        </li>
      )}
    </ol>
  )
}

async function act(fn: () => Promise<unknown>, done: string) {
  try {
    await fn()
    toast.success(done)
  } catch (e) {
    toast.error(e instanceof Error ? e.message : String(e))
  }
}

function GroupCard({ g, doc }: { g: HistoryGroup; doc?: string }) {
  const { api, me } = useDrafts()
  const [open, setOpen] = useState(false)
  const who = g.kind === 'event' ? 'Legion' : actorName(g.actor, me)
  const items = g.summary.docs.filter((d) => !doc || d.doc === doc || d.doc === null)
  return (
    <li className="space-y-2 rounded-md border p-3 text-sm">
      <div className="flex items-start gap-2">
        <button
          type="button"
          className="flex min-w-0 flex-1 items-start gap-1 text-left"
          aria-expanded={open}
          onClick={() => setOpen((o) => !o)}
        >
          {open ? (
            <ChevronDownIcon className="mt-0.5 size-4 shrink-0" />
          ) : (
            <ChevronRightIcon className="mt-0.5 size-4 shrink-0" />
          )}
          <span className="min-w-0">
            <span className="font-medium">{who}</span>
            <span className="text-muted-foreground"> · {ago(g.ended_at)}</span>
            {g.kind === 'turn' && <span className="text-muted-foreground"> · one turn</span>}
            <span className="block text-muted-foreground">
              {items.flatMap((d) => d.items).join(' · ') ||
                g.summary.headline ||
                g.records[0]?.kind.replace(/_/g, ' ')}
            </span>
          </span>
        </button>
        {g.kind === 'turn' && g.turn_id && (
          <Button
            size="xs"
            variant="outline"
            disabled={!g.undo_turn?.ok}
            title={g.undo_turn?.ok ? 'Undo every change of this turn' : g.undo_turn?.reason}
            onClick={() => {
              if (window.confirm('Undo everything the agent changed in this turn?'))
                void act(() => api.undoTurn(g.turn_id as string), 'Turn undone')
            }}
          >
            <Undo2Icon /> Undo turn
          </Button>
        )}
      </div>
      {g.kind === 'turn' && !g.undo_turn?.ok && g.undo_turn?.reason && open && (
        <p className="text-xs text-muted-foreground">{g.undo_turn.reason}</p>
      )}
      {open && (
        <ul className="space-y-3 border-l-2 pl-3">
          {g.records.map((r) => (
            <RecordItem key={r.id} r={r} />
          ))}
        </ul>
      )}
    </li>
  )
}

function verb(r: HistoryRecord): string {
  if (r.undo_of) return 'undone'
  if (r.detail && 'restored_from' in r.detail) return 'older version restored'
  if (SECTION_KINDS.has(r.kind)) {
    if (!r.before) return 'written'
    if (!r.after) return 'cleared'
    return r.rewritten ? 'rewritten' : 'edited'
  }
  return r.kind.replace(/^(block|doc|question|comment|stage|feedback)_/, '').replace(/_/g, ' ')
}

function RecordItem({ r }: { r: HistoryRecord }) {
  const { api } = useDrafts()
  const section = SECTION_KINDS.has(r.kind) && r.doc && r.section && r.doc !== 'interview'
  return (
    <li className="space-y-1">
      <p>
        <span className="font-medium">{r.label || r.section || typeLabel(r.doc ?? '')}</span>{' '}
        <span className="text-muted-foreground">{verb(r)}</span>
        <span className="text-xs text-muted-foreground">
          {' '}
          · {new Date(r.at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}
        </span>
        {r.rewritten && (
          <Badge variant="outline" className="ml-2">
            Rewritten
          </Badge>
        )}
      </p>
      {r.diff && r.diff.length > 0 && (
        <DiffText diff={r.diff} className="rounded bg-muted/40 p-2" />
      )}
      <div className="flex flex-wrap gap-2">
        <Button
          size="xs"
          variant="ghost"
          disabled={!r.undo.ok}
          title={r.undo.ok ? 'Undo this change' : r.undo.reason}
          aria-label={`Undo: ${r.label || r.kind}`}
          onClick={() => void act(() => api.undoChange(r.id), 'Undone')}
        >
          <Undo2Icon /> Undo
        </Button>
        {section && (
          <Button
            size="xs"
            variant="ghost"
            onClick={() =>
              void act(
                () => api.restore(r.doc as string, r.section as string, r.rev),
                'That version is back',
              )
            }
          >
            <RotateCcwIcon /> Restore this version
          </Button>
        )}
      </div>
    </li>
  )
}
