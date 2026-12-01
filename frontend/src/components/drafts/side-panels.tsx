import { useState } from 'react'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/textarea'
import { actorName, type Activity, type StageName, type Thread } from '@/lib/drafts'
import { useDrafts } from './context'
import { agentStatus, typeLabel } from '@/lib/drafts-view'

const when = (at: string) =>
  new Date(at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })

/** Plain-language lines from the agent's activity posts, grouped per turn, each linking to its
 * section. */
export function ActivityPanel({ stage }: { stage: StageName }) {
  const { drafts, open, me } = useDrafts()
  const status = agentStatus(drafts.turns[stage])
  const groups: { turn: string | null; items: Activity[] }[] = []
  for (const a of [...drafts.activity].reverse()) {
    const last = groups[groups.length - 1]
    if (last && last.turn === (a.turn_id ?? null)) last.items.push(a)
    else groups.push({ turn: a.turn_id ?? null, items: [a] })
  }
  return (
    <div className="space-y-3 text-sm">
      <p className="flex items-center gap-2" role="status" aria-live="polite">
        <span
          className={`size-2 rounded-full ${status.busy ? 'animate-pulse bg-primary' : 'bg-muted-foreground/40'}`}
          aria-hidden
        />
        Agent: {status.text}
      </p>
      {groups.length === 0 && <p className="text-muted-foreground">Nothing yet.</p>}
      {groups.map((g, i) => (
        <div key={`${g.turn}-${i}`} className="space-y-1 border-l-2 pl-3">
          {g.items.map((a, j) => (
            <p key={j}>
              <span className="text-xs text-muted-foreground">{when(a.at)} </span>
              {a.actor.kind === 'agent' ? '' : `${actorName(a.actor, me)}: `}
              {a.doc ? (
                <button
                  type="button"
                  className="text-left hover:underline"
                  onClick={() => open({ doc: a.doc as string, target: a.section ?? undefined })}
                >
                  {a.text}
                </button>
              ) : (
                a.text
              )}
            </p>
          ))}
        </div>
      ))}
    </div>
  )
}

/** Open comment threads, with replies; resolved ones hide (they're kept and published). */
export function CommentsPanel() {
  const { drafts } = useDrafts()
  const [showResolved, setShowResolved] = useState(false)
  const threads = Object.values(drafts.threads).filter((t) => showResolved || t.status === 'open')
  return (
    <div className="space-y-3 text-sm">
      {threads.length === 0 && (
        <p className="text-muted-foreground">
          No open comments. Select text in a document to comment on it.
        </p>
      )}
      {threads.map((t) => (
        <ThreadCard key={t.thread} t={t} />
      ))}
      <Button
        variant="link"
        size="sm"
        className="h-auto p-0"
        onClick={() => setShowResolved((v) => !v)}
      >
        {showResolved ? 'Hide resolved' : 'Show resolved'}
      </Button>
    </div>
  )
}

function ThreadCard({ t }: { t: Thread }) {
  const { api, open, me } = useDrafts()
  const [reply, setReply] = useState('')
  const act = async (fn: () => Promise<unknown>) => {
    try {
      await fn()
      setReply('')
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e))
    }
  }
  return (
    <div
      className={`space-y-2 rounded-md border p-3 ${t.status === 'resolved' ? 'opacity-60' : ''}`}
    >
      <button
        type="button"
        className="text-xs text-muted-foreground hover:underline"
        onClick={() => open({ doc: t.doc, target: t.section })}
      >
        {typeLabel(t.doc)} › {t.section}
      </button>
      {t.quote && (
        <p className="border-l-2 pl-2 text-xs text-muted-foreground italic">“{t.quote}”</p>
      )}
      {t.messages.map((m, i) => (
        <p key={i}>
          <span className="font-medium">{actorName(m.actor, me)}:</span> {m.text}
        </p>
      ))}
      {t.status === 'open' && (
        <div className="space-y-2">
          <Textarea
            aria-label="Reply"
            placeholder="Reply"
            className="min-h-12"
            value={reply}
            onChange={(e) => setReply(e.target.value)}
          />
          <div className="flex gap-2">
            <Button
              size="xs"
              disabled={!reply.trim()}
              onClick={() => void act(() => api.reply(t.thread, reply.trim()))}
            >
              Reply
            </Button>
            <Button size="xs" variant="ghost" onClick={() => void act(() => api.resolve(t.thread))}>
              Resolve
            </Button>
          </div>
        </div>
      )}
    </div>
  )
}
