import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { CheckIcon, CircleIcon, LockIcon, PencilLineIcon, RotateCcwIcon } from 'lucide-react'
import { toast } from 'sonner'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { useNav } from '@/components/change/nav'
import {
  CLIENT_ID,
  currentStage,
  draftsApi,
  openQuestions,
  STAGE_LABEL,
  STAGES,
  STATE_LABEL,
  type DraftsState,
  type Issue,
  type Mode,
  type StageName,
  type StageView,
} from '@/lib/drafts'
import { agentStatus, typeLabel } from '@/lib/drafts-view'
import { useSettings } from '@/lib/settings'
import { needsDecision } from '@/lib/tickets'
import type { ChangeState } from '@/lib/types'
import { DraftsContext, type DraftsCtx, type Place } from './context'
import { DocPanel } from './doc-panel'
import { InterviewPanel } from './interview-panel'
import { Progress } from './progress'
import { ActivityPanel, CommentsPanel } from './side-panels'

const FOLLOW_QUIET_MS = 10_000

/** The Drafts tab (09): the stage stepper, the stage's documents, the document panel and the
 * Interview / Activity / Comments panel. State comes from the change stream; actions are the
 * drafting API as the person (their approver name) from this tab. */
export function DraftsTab({
  cid,
  state,
  drafts,
  patch,
}: {
  cid: string
  state: ChangeState
  drafts: DraftsState
  patch: (f: (d: DraftsState) => DraftsState) => void
}) {
  const who = useSettings()
  const api = useMemo(() => draftsApi(cid, who, CLIENT_ID), [cid, who])
  const nav = useNav()
  const ov = drafts.overview
  const [stage, setStage] = useState<StageName | null>(null)
  const shown = stage ?? currentStage(ov)
  const docs = (ov?.documents ?? []).filter((d) => d.stage === shown)
  const [history, setHistory] = useState<{ stack: Place[]; at: number }>({ stack: [], at: -1 })
  const place = history.stack[history.at] ?? (docs[0] ? { doc: docs[0].doc } : null)
  const [side, setSide] = useState<'interview' | 'activity' | 'comments'>('interview')
  const [pane, setPane] = useState<'docs' | 'doc' | 'side'>('doc')
  const [focusQid, setFocusQid] = useState<string | null>(null)
  const [follow, setFollow] = useState(true)
  const lastTouch = useRef(0)
  const [announce, setAnnounce] = useState('')
  const unread = useUnread(api, ov?.rev, place?.doc)

  const here = useRef<Place | null>(null)
  here.current = place
  // through a ref, so ``open`` stays the same function as the overview moves on (the rendered
  // documents' components depend on it)
  const docsRef = useRef(ov?.documents)
  useEffect(() => {
    docsRef.current = ov?.documents
  }, [ov?.documents])
  const stageOf = useCallback(
    (doc: string) => docsRef.current?.find((x) => x.doc === doc)?.stage ?? null,
    [],
  )
  const open = useCallback(
    (p: Place) => {
      setHistory((h) => {
        // the document shown first (no history yet) is where Back returns to
        const before = h.stack.length
          ? h.stack.slice(0, h.at + 1)
          : here.current
            ? [here.current]
            : []
        const stack = [...before, p].slice(-50)
        return { stack, at: stack.length - 1 }
      })
      setPane('doc')
      const s = stageOf(p.doc)
      if (s) setStage(s)
    },
    [stageOf],
  )
  const go = (d: number) => {
    const to = history.stack[history.at + d]
    if (!to) return
    setHistory((h) => ({ ...h, at: h.at + d }))
    const s = stageOf(to.doc)
    if (s) setStage(s)
  }
  const showQuestion = useCallback(
    (qid: string) => {
      setSide('interview')
      setPane('side')
      setFocusQid(qid)
      const q = drafts.questions[qid]
      if (q) setStage(q.stage)
    },
    [drafts.questions],
  )
  const ctx = useMemo<DraftsCtx>(
    () => ({
      cid,
      api,
      drafts,
      me: who.approver,
      stage: shown,
      open,
      showQuestion,
      patch,
      touched: () => {
        lastTouch.current = Date.now()
      },
    }),
    [cid, api, drafts, who.approver, shown, open, showQuestion, patch],
  )

  // Follow agent: switch to where it writes, unless the person is busy here (09)
  const focusKey = drafts.focus
    ? `${drafts.focus.doc}/${drafts.focus.section}/${drafts.focus.until}`
    : ''
  useEffect(() => {
    const f = drafts.focus
    if (!f || !place || f.doc === place.doc) return
    const editing = Object.values(drafts.locks).some((l) => l.client_id === CLIENT_ID)
    const busy =
      editing ||
      Date.now() - lastTouch.current < FOLLOW_QUIET_MS ||
      (side === 'interview' && pane === 'side')
    const where = `${f.section} in the ${typeLabel(f.doc).toLowerCase()}`
    if (follow && !busy) open({ doc: f.doc, target: f.section })
    else
      toast(`Agent is writing ${where}`, {
        action: { label: 'View', onClick: () => open({ doc: f.doc, target: f.section }) },
      })
    // eslint-disable-next-line react-hooks/exhaustive-deps -- on a new focus only
  }, [focusKey])

  // announcements: the agent finished, new questions
  const turn = drafts.turns[shown]
  const openCount = openQuestions(drafts, shown).length
  const prevOpen = useRef(openCount)
  useEffect(() => {
    if (turn?.state === 'finished') setAnnounce('Agent finished')
  }, [turn?.state, turn?.at])
  useEffect(() => {
    if (openCount > prevOpen.current) {
      const n = openCount - prevOpen.current
      setAnnounce(`${n} new question${n > 1 ? 's' : ''}`)
    }
    prevOpen.current = openCount
  }, [openCount])

  if (!ov)
    return (
      <p className="p-4 text-sm text-muted-foreground">
        This change has no drafting workspace yet.
      </p>
    )
  const st = ov.stages.find((s) => s.stage === shown)
  const editable = st?.state === 'drafting'
  const decisions = needsDecision(state)
  const deliveryStarted = state.tickets.some((t) => t.id === 'delivery' && t.status !== 'pending')
  const status = agentStatus(turn)
  return (
    <DraftsContext value={ctx}>
      <div className="space-y-3">
        <p className="sr-only" aria-live="polite">
          {announce}
        </p>
        <StageStepper
          stages={ov.stages}
          shown={shown}
          onPick={(s) => {
            setStage(s)
            setHistory({ stack: [], at: -1 })
          }}
        />
        {st && (
          <StageHeader
            st={st}
            api={api}
            decisions={decisions}
            onSignoff={(id) => nav.openTicket(id)}
            deliveryStarted={deliveryStarted}
            agent={status.text}
          />
        )}
        <div className="flex gap-1 lg:hidden" role="tablist" aria-label="Areas">
          {(
            [
              ['docs', 'Documents'],
              ['doc', 'Document'],
              ['side', 'Interview & activity'],
            ] as const
          ).map(([id, label]) => (
            <Button
              key={id}
              size="sm"
              role="tab"
              aria-selected={pane === id}
              variant={pane === id ? 'secondary' : 'ghost'}
              onClick={() => setPane(id)}
            >
              {label}
              {id === 'side' && openCount > 0 && <Badge variant="destructive">{openCount}</Badge>}
            </Button>
          ))}
        </div>
        <div className="grid gap-4 lg:grid-cols-[13rem_minmax(0,1fr)_22rem]">
          <aside
            className={`${pane === 'docs' ? '' : 'hidden'} space-y-1 lg:block`}
            aria-label="Documents"
          >
            <h3 className="text-xs font-medium text-muted-foreground uppercase">Documents</h3>
            {docs.map((d) => (
              <button
                key={d.doc}
                type="button"
                onClick={() => open({ doc: d.doc })}
                aria-current={place?.doc === d.doc}
                className={`block w-full space-y-1 rounded-md p-2 text-left text-sm hover:bg-muted ${place?.doc === d.doc ? 'bg-muted' : ''}`}
              >
                <span className="flex items-center gap-1">
                  {unread.has(d.doc) && place?.doc !== d.doc && (
                    <span
                      className="size-2 shrink-0 rounded-full bg-primary"
                      role="img"
                      aria-label="New changes"
                    />
                  )}
                  {d.title || typeLabel(d.doc)}
                  {(['risk', 'oracle', 'environment', 'tickets'].includes(d.doc) ||
                    d.doc === 'interview') && (
                    <span className="text-xs text-muted-foreground">(view)</span>
                  )}
                </span>
                <Progress value={d.progress} compact />
              </button>
            ))}
            <button
              type="button"
              onClick={() => showQuestion(openQuestions(drafts, shown)[0]?.id ?? '')}
              className="flex w-full items-center gap-2 rounded-md p-2 text-left text-sm hover:bg-muted"
            >
              Interview {openCount > 0 && <Badge variant="destructive">{openCount}</Badge>}
            </button>
            <button
              type="button"
              onClick={() => open({ doc: 'notes' })}
              className="block w-full rounded-md p-2 text-left text-sm hover:bg-muted"
            >
              Notes
            </button>
          </aside>
          <section
            aria-label="Document"
            className={`${pane === 'doc' ? '' : 'hidden'} min-w-0 lg:block`}
          >
            {place ? (
              <DocPanel
                place={place}
                stage={shown}
                editable={!!editable}
                back={history.at > 0 ? () => go(-1) : undefined}
                forward={history.at < history.stack.length - 1 ? () => go(1) : undefined}
                crumbs={history.stack.slice(Math.max(0, history.at - 3), history.at + 1)}
                follow={follow}
                setFollow={setFollow}
              />
            ) : (
              <p className="text-sm text-muted-foreground">
                {st?.state === 'not_started'
                  ? `The ${STAGE_LABEL[shown].toLowerCase()} stage hasn't started yet.`
                  : 'No documents yet.'}
              </p>
            )}
            {st && editable && <FinaliseBar stage={shown} rev={ov.rev} api={api} />}
          </section>
          <aside className={`${pane === 'side' ? '' : 'hidden'} min-w-0 lg:block`}>
            <Tabs value={side} onValueChange={(v) => setSide(v as typeof side)}>
              <TabsList>
                <TabsTrigger value="interview">
                  Interview {openCount > 0 && <Badge variant="destructive">{openCount}</Badge>}
                </TabsTrigger>
                <TabsTrigger value="activity">Activity</TabsTrigger>
                <TabsTrigger value="comments">
                  Comments{' '}
                  {ov.open_comments > 0 && <Badge variant="secondary">{ov.open_comments}</Badge>}
                </TabsTrigger>
              </TabsList>
              <TabsContent value="interview">
                <InterviewPanel stage={shown} focusQid={focusQid} />
              </TabsContent>
              <TabsContent value="activity">
                <ActivityPanel stage={shown} />
              </TabsContent>
              <TabsContent value="comments">
                <CommentsPanel />
              </TabsContent>
            </Tabs>
          </aside>
        </div>
      </div>
    </DraftsContext>
  )
}

/** Documents someone else changed since the person last looked (the sidebar's dots), fresh as
 * the workspace moves on and when the person leaves a document. */
function useUnread(api: ReturnType<typeof draftsApi>, rev: number | undefined, here?: string) {
  const [unread, setUnread] = useState<Set<string>>(new Set())
  useEffect(() => {
    if (rev === undefined) return
    let live = true
    const t = setTimeout(() => {
      api.bookmarks().then(
        (b) => live && setUnread(new Set(b.unread)),
        () => undefined,
      )
    }, 800)
    return () => {
      live = false
      clearTimeout(t)
    }
  }, [api, rev, here])
  return unread
}

const STATE_ICON: Record<string, typeof CircleIcon> = {
  accepted: CheckIcon,
  drafting: PencilLineIcon,
  frozen: LockIcon,
}

function StageStepper({
  stages,
  shown,
  onPick,
}: {
  stages: StageView[]
  shown: StageName
  onPick: (s: StageName) => void
}) {
  return (
    <ol className="flex flex-wrap items-center gap-2" aria-label="Stages">
      {STAGES.map((name, i) => {
        const s = stages.find((x) => x.stage === name)
        const Icon = STATE_ICON[s?.state ?? ''] ?? CircleIcon
        return (
          <li key={name} className="flex items-center gap-2">
            {i > 0 && <span className="h-px w-6 bg-border" aria-hidden />}
            <button
              type="button"
              aria-current={shown === name ? 'step' : undefined}
              onClick={() => onPick(name)}
              className={`flex items-center gap-2 rounded-md px-2 py-1 text-sm ${shown === name ? 'bg-muted font-medium' : 'hover:bg-muted'}`}
            >
              <span className="text-muted-foreground">{i + 1}</span>
              {STAGE_LABEL[name]}
              <Icon className="size-4" aria-hidden />
              <span className="text-xs text-muted-foreground">
                {STATE_LABEL[s?.state ?? 'not_started']}
              </span>
              {s?.needs_review && <Badge variant="outline">Needs review</Badge>}
            </button>
          </li>
        )
      })}
    </ol>
  )
}

function StageHeader({
  st,
  api,
  decisions,
  onSignoff,
  deliveryStarted,
  agent,
}: {
  st: StageView
  api: ReturnType<typeof draftsApi>
  decisions: string[]
  onSignoff: (ticket: string) => void
  deliveryStarted: boolean
  agent: string
}) {
  const act = async (fn: () => Promise<unknown>, done?: string) => {
    try {
      await fn()
      if (done) toast.success(done)
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e))
    }
  }
  const reopen = () => {
    const reason = window.prompt('What do you want to change? (optional)')
    if (reason === null) return
    void act(
      () => api.reopen(st.stage, reason.trim() || undefined),
      `${STAGE_LABEL[st.stage]} reopened`,
    )
  }
  return (
    <div className="flex flex-wrap items-center gap-3 rounded-md border px-3 py-2 text-sm">
      <span className="font-medium">{STAGE_LABEL[st.stage]}</span>
      <span className="text-muted-foreground">{STATE_LABEL[st.state]}</span>
      {st.state === 'drafting' && (
        <label className="flex items-center gap-2">
          Mode
          <select
            aria-label="Mode"
            className="h-7 rounded-md border bg-background px-1"
            value={st.mode ?? 'explore'}
            onChange={(e) => void act(() => api.mode(st.stage, e.target.value as Mode))}
          >
            <option value="explore">Explore</option>
            <option value="draft_first">Draft first</option>
          </select>
        </label>
      )}
      {st.state === 'awaiting_signoff' && decisions.length > 0 && (
        <Button size="sm" variant="outline" onClick={() => decisions[0] && onSignoff(decisions[0])}>
          {st.stage === 'intent'
            ? 'Waiting for your sign-off — open it'
            : 'Waiting for sign-off by a decision owner — open it'}
        </Button>
      )}
      {st.state === 'accepted' &&
        (deliveryStarted ? (
          <span className="text-muted-foreground">
            Delivery has started: start a new change to change this.
          </span>
        ) : (
          <Button size="sm" variant="outline" onClick={reopen}>
            <RotateCcwIcon /> Reopen
          </Button>
        ))}
      <span className="ml-auto text-xs text-muted-foreground" role="status">
        Agent: {agent}
      </span>
    </div>
  )
}

/** Finalise, enabled only when the stage is complete; otherwise what's blocking, in plain
 * words (09 § Footer). */
function FinaliseBar({
  stage,
  rev,
  api,
}: {
  stage: StageName
  rev: number
  api: ReturnType<typeof draftsApi>
}) {
  const [check, setCheck] = useState<{ complete: boolean; issues: Issue[] } | null>(null)
  const [busy, setBusy] = useState(false)
  const [open, setOpen] = useState(false)
  useEffect(() => {
    let live = true
    api.stageCheck(stage).then(
      (c) => live && setCheck(c),
      () => undefined,
    )
    return () => {
      live = false
    }
  }, [api, stage, rev])
  const finalise = async () => {
    setBusy(true)
    try {
      await api.finalise(stage)
      toast.success('Finalised: publishing now')
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }
  const n = check?.issues.length ?? 0
  return (
    <div className="sticky bottom-0 mt-6 space-y-2 border-t bg-background py-3">
      <div className="flex flex-wrap items-center gap-3">
        <Button disabled={!check?.complete || busy} onClick={() => void finalise()}>
          Finalise {STAGE_LABEL[stage].toLowerCase()}
        </Button>
        {check && !check.complete && (
          <button
            type="button"
            className="text-sm text-muted-foreground hover:underline"
            aria-expanded={open}
            onClick={() => setOpen((o) => !o)}
          >
            {n} thing{n === 1 ? '' : 's'} left {open ? '▴' : '▾'}
          </button>
        )}
      </div>
      {open && check && (
        <ul className="ml-4 list-disc text-sm text-muted-foreground">
          {check.issues.map((i, k) => (
            <li key={k}>{i.message}</li>
          ))}
        </ul>
      )}
    </div>
  )
}
