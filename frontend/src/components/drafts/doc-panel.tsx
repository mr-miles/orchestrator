import { useEffect, useMemo, useRef, useState } from 'react'
import {
  ArrowLeftIcon,
  ArrowRightIcon,
  CircleCheckIcon,
  CircleDashedIcon,
  CircleDotIcon,
  CircleIcon,
  HistoryIcon,
  MessageSquarePlusIcon,
  PencilIcon,
  PlusIcon,
  Trash2Icon,
} from 'lucide-react'
import { toast } from 'sonner'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { Switch } from '@/components/ui/switch'
import { Textarea } from '@/components/ui/textarea'
import {
  CLIENT_ID,
  lockKey,
  withDoc,
  type Backlink,
  type DocView,
  type Highlights,
  type SectionChange,
  type SectionStatus,
  type SectionView,
  type StageName,
} from '@/lib/drafts'
import {
  ago,
  byWords,
  focusLive,
  linkedQuestions,
  READ_ONLY_DOCS,
  ruleOf,
  typeLabel,
  type RuleSection,
  type Rules,
} from '@/lib/drafts-view'
import { useDrafts, type Place } from './context'
import { ChangesBar, RemovedStubs } from './highlights'
import { DiffText, HistoryButton, HistorySheet } from './history-panel'
import { useHighlights } from './use-highlights'
import { Progress } from './progress'
import { RefList, Rendered, UsedBy } from './rendered'
import { SectionEditor } from './section-editor'

const STATUS_ICON: Record<SectionStatus, { icon: typeof CircleIcon; label: string }> = {
  done: { icon: CircleCheckIcon, label: 'Done' },
  open: { icon: CircleDotIcon, label: 'Open' },
  missing: { icon: CircleDashedIcon, label: 'Not started' },
  empty: { icon: CircleIcon, label: 'Optional, not started' },
}

/** The document panel (09): header with progress and navigation, sections in schema order,
 * linked questions under them, editors for the person's sections. */
export function DocPanel({
  place,
  stage,
  editable,
  back,
  forward,
  crumbs,
  follow,
  setFollow,
}: {
  place: Place
  stage: StageName
  editable: boolean
  back?: () => void
  forward?: () => void
  crumbs: Place[]
  follow: boolean
  setFollow: (v: boolean) => void
}) {
  const { api, drafts, patch, open, touched } = useDrafts()
  const view = drafts.docs[place.doc]
  const [rules, setRules] = useState<Rules | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [editing, setEditing] = useState<string | null>(null)
  const [historyOf, setHistoryOf] = useState<{ section?: string } | null>(null)
  const panel = useRef<HTMLDivElement>(null)
  const { hl, done } = useHighlights(place.doc, view?.rev)
  const backlinks = useBacklinks(place.doc, drafts.overview?.rev)

  // the document over REST once; the stream keeps it current from then on
  useEffect(() => {
    let live = true
    setError(null)
    setEditing(null)
    api.doc(place.doc).then(
      (d) => live && patch((s) => withDoc(s, d)),
      (e: unknown) => live && setError(e instanceof Error ? e.message : String(e)),
    )
    return () => {
      live = false
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- the document named by the place
  }, [place.doc, api])
  useEffect(() => {
    let live = true
    setRules(null)
    if (place.doc === 'notes' || READ_ONLY_DOCS.has(place.doc)) return
    getSchema(api, place.doc).then(
      (r) => live && setRules(r),
      () => undefined,
    )
    return () => {
      live = false
    }
  }, [api, place.doc])
  // scroll to the section or item asked for
  useEffect(() => {
    if (!place.target || !view) return
    const el =
      panel.current?.querySelector(`[data-item="${place.target}"]`) ??
      panel.current?.querySelector(`[data-section="${CSS.escape(place.target)}"]`)
    el?.scrollIntoView?.({ block: 'center', behavior: 'smooth' })
  }, [place.target, view])

  if (error) return <p className="p-4 text-sm text-destructive">{error}</p>
  if (!view) return <Skeleton className="h-96 w-full" />
  const readOnly = !editable || READ_ONLY_DOCS.has(place.doc)
  const summary = summaryOf(view, rules)
  return (
    <div
      ref={panel}
      className="mx-auto max-w-[72ch] space-y-5"
      onPointerDown={touched}
      onWheel={touched}
      onKeyDown={touched}
    >
      <header className="space-y-2 border-b pb-3">
        <div className="flex flex-wrap items-center gap-1 text-xs text-muted-foreground">
          <Button variant="ghost" size="icon-xs" aria-label="Back" disabled={!back} onClick={back}>
            <ArrowLeftIcon />
          </Button>
          <Button
            variant="ghost"
            size="icon-xs"
            aria-label="Forward"
            disabled={!forward}
            onClick={forward}
          >
            <ArrowRightIcon />
          </Button>
          <nav aria-label="Recent documents" className="flex flex-wrap items-center gap-1">
            {crumbs.map((c, i) => (
              <span key={`${c.doc}-${i}`} className="flex items-center gap-1">
                {i > 0 && <span aria-hidden>›</span>}
                <button type="button" className="hover:underline" onClick={() => open(c)}>
                  {typeLabel(c.doc)}
                  {c.target ? ` › ${c.target}` : ''}
                </button>
              </span>
            ))}
          </nav>
          <label className="ml-auto flex items-center gap-2">
            <Switch checked={follow} onCheckedChange={setFollow} aria-label="Follow agent" />
            Follow agent
          </label>
        </div>
        <p className="text-xs font-medium tracking-wide text-muted-foreground uppercase">
          {typeLabel(place.doc)}
          {readOnly && (
            <Badge variant="outline" className="ml-2">
              view only
            </Badge>
          )}
        </p>
        <div className="flex items-start gap-2">
          <h2 className="text-xl font-semibold">{view.title}</h2>
          <span className="ml-auto">
            <HistoryButton onClick={() => setHistoryOf({})} />
          </span>
        </div>
        <Progress value={view.progress} label={summary} missing={missingOf(view)} />
      </header>
      {hl && <ChangesBar hl={hl} onDone={done} root={panel} />}
      {hl && <RemovedStubs hl={hl} />}
      <HistorySheet
        doc={place.doc}
        section={historyOf?.section}
        open={historyOf !== null}
        onOpenChange={(v) => !v && setHistoryOf(null)}
      />
      {READ_ONLY_DOCS.has(place.doc) ? (
        <ReadableJson content={view.sections[0]?.content ?? ''} />
      ) : (
        <Sections
          view={view}
          rules={rules}
          stage={stage}
          readOnly={readOnly}
          editing={editing}
          setEditing={setEditing}
          highlight={place.target}
          changes={hl}
          onHistory={(section) => setHistoryOf({ section })}
          backlinks={backlinks}
        />
      )}
    </div>
  )
}

/** What cites the document's items, fresh as the workspace moves on (other documents cite). */
function useBacklinks(doc: string, rev: number | undefined): Record<string, Backlink[]> {
  const { api } = useDrafts()
  const [links, setLinks] = useState<{ doc: string; links: Record<string, Backlink[]> } | null>(
    null,
  )
  useEffect(() => {
    if (READ_ONLY_DOCS.has(doc) || doc === 'notes') return
    let live = true
    const t = setTimeout(() => {
      api.backlinks(doc).then(
        (r) => live && setLinks({ doc, links: r.backlinks ?? NO_LINKS }),
        () => undefined,
      )
    }, 300)
    return () => {
      live = false
      clearTimeout(t)
    }
  }, [api, doc, rev])
  return links?.doc === doc ? links.links : NO_LINKS
}
const NO_LINKS: Record<string, Backlink[]> = {}

const schemaCache = new Map<string, Promise<Rules>>()
function getSchema(api: ReturnType<typeof useDrafts>['api'], doc: string): Promise<Rules> {
  const key = `${api.base}:${doc.startsWith('specs/') ? 'specs/' : doc}`
  let p = schemaCache.get(key)
  if (!p) {
    p = api.schemaOf(doc).then((r) => r.rules as Rules)
    schemaCache.set(key, p)
    p.catch(() => schemaCache.delete(key))
  }
  return p
}

function summaryOf(view: DocView, rules: Rules | null): string {
  const required = view.sections.filter(
    (s) => ruleOf(rules, s.key)?.required ?? s.status !== 'empty',
  )
  const done = required.filter((s) => s.status === 'done').length
  return required.length
    ? `${done} of ${required.length} parts done`
    : `${Math.round(view.progress * 100)}% done`
}

function missingOf(view: DocView): string[] {
  const out = view.sections
    .filter((s) => s.status === 'missing')
    .map((s) => `${s.heading} hasn't been written yet`)
  out.push(
    ...view.sections
      .filter((s) => s.status === 'open')
      .map((s) => `${s.heading} has something open`),
  )
  out.push(...view.issues.filter((i) => !i.section).map((i) => i.message))
  return out
}

function Sections({
  view,
  rules,
  stage,
  readOnly,
  editing,
  setEditing,
  highlight,
  changes,
  onHistory,
  backlinks,
}: {
  view: DocView
  rules: Rules | null
  stage: StageName
  readOnly: boolean
  editing: string | null
  setEditing: (k: string | null) => void
  highlight?: string
  changes: Highlights | null
  onHistory: (section: string) => void
  backlinks: Record<string, Backlink[]>
}) {
  const { api } = useDrafts()
  const fixedBefore = view.sections.filter((s) => !s.key.includes('.'))
  const blocks = view.blocks
  const noun = rules?.repeat?.noun ?? 'item'
  const sectionEl = (s: SectionView) => (
    <SectionBlock
      key={s.key}
      doc={view.doc}
      section={s}
      rule={ruleOf(rules, s.key)}
      readOnly={readOnly}
      editing={editing === s.key}
      onEdit={() => setEditing(s.key)}
      onClose={() => setEditing(null)}
      highlight={highlight}
      stage={stage}
      change={changes?.sections.find((c) => c.key === s.key)}
      onHistory={() => onHistory(s.key)}
      backlinks={backlinks}
    />
  )
  const addBlock = async () => {
    const title = window.prompt(`A short title for the new ${noun}`)?.trim()
    if (!title) return
    try {
      await api.addBlock(view.doc, title)
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e))
    }
  }
  const retire = async (id: string) => {
    const reason = window.prompt(`Remove ${id}? Its id won't be used again. Why remove it?`)?.trim()
    if (!reason) return
    try {
      await api.retireBlock(view.doc, id, reason)
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e))
    }
  }
  // fixed sections before the blocks, the blocks, then those after (as the server orders them)
  const firstBlock = view.sections.findIndex((s) => s.key.includes('.'))
  const before = firstBlock < 0 ? fixedBefore : view.sections.slice(0, firstBlock)
  const after =
    firstBlock < 0 ? [] : view.sections.slice(firstBlock).filter((s) => !s.key.includes('.'))
  return (
    <div className="space-y-6">
      {before.map(sectionEl)}
      {rules?.repeat && (
        <div className="space-y-6">
          {blocks.map((b) => (
            <section
              key={b.id}
              className="space-y-4 rounded-lg border p-4"
              data-item={b.id}
              id={`item-${b.id}`}
            >
              <div className="flex items-center gap-2">
                <h3 className={`text-lg font-semibold ${highlight === b.id ? 'text-primary' : ''}`}>
                  <span className="font-mono">{b.id}</span> — {b.title}
                </h3>
                <UsedBy links={backlinks[b.id]} title="See" />
                {!readOnly && (
                  <Button
                    variant="ghost"
                    size="icon-xs"
                    className="ml-auto"
                    aria-label={`Remove ${b.id}`}
                    onClick={() => void retire(b.id)}
                  >
                    <Trash2Icon />
                  </Button>
                )}
              </div>
              {view.sections.filter((s) => s.key.startsWith(`${b.id}.`)).map(sectionEl)}
            </section>
          ))}
          {!readOnly && (
            <Button variant="outline" size="sm" onClick={() => void addBlock()}>
              <PlusIcon /> Add {noun}
            </Button>
          )}
        </div>
      )}
      {after.map(sectionEl)}
    </div>
  )
}

/** One section: heading and status, its content (or what it's for, if empty), linked questions,
 * who's editing or writing it, and the editor while open. Select text to comment on it. */
function SectionBlock({
  doc,
  section,
  rule,
  readOnly,
  editing,
  onEdit,
  onClose,
  highlight,
  change,
  onHistory,
  backlinks,
}: {
  doc: string
  section: SectionView
  rule?: RuleSection
  readOnly: boolean
  editing: boolean
  onEdit: () => void
  onClose: () => void
  highlight?: string
  stage: StageName
  change?: SectionChange
  onHistory: () => void
  backlinks: Record<string, Backlink[]>
}) {
  const { api, drafts, showQuestion, me } = useDrafts()
  const [diffOn, setDiffOn] = useState<boolean | null>(null)
  const showDiff = !!change && !editing && (diffOn ?? !change.rewritten)
  const [quote, setQuote] = useState<{ quote: string; prefix: string; suffix: string } | null>(null)
  const [commenting, setCommenting] = useState(false)
  const [text, setText] = useState('')
  const [refs, setRefs] = useState<Record<string, { text: string; doc: string }> | null>(null)
  const lock = drafts.locks[lockKey(doc, section.key)]
  const mine = lock?.client_id === CLIENT_ID
  const lockedElsewhere = lock && !mine
  const focus = drafts.focus
  const agentHere = focusLive(focus, doc, section.key)
  const agentOnly = rule?.author === 'agent' || rule?.format === 'technical'
  const canEdit = !readOnly && !agentOnly && doc !== 'interview'
  const recent = drafts.changed[doc]
  const justChanged =
    recent &&
    recent.sections.includes(section.key) &&
    recent.by.kind === 'agent' &&
    !editing &&
    !change
  const linked = useMemo(
    () => linkedQuestions(drafts.questions, doc, section.key),
    [drafts.questions, doc, section.key],
  )

  // reference lists: the referenced items' text, for the chips
  useEffect(() => {
    if (!rule?.item_ref || !section.content.trim()) return
    let live = true
    api.refs(doc, section.key).then(
      (r) =>
        live &&
        setRefs(Object.fromEntries(r.options.map((o) => [o.id, { text: o.text, doc: o.doc }]))),
      () => live && setRefs({}),
    )
    return () => {
      live = false
    }
  }, [api, doc, section.key, section.hash, section.content, rule?.item_ref])

  const pickQuote = () => {
    const sel = window.getSelection()
    const t = sel?.toString().trim() ?? ''
    if (!t || t.length > 500) return setQuote(null)
    const idx = section.content.indexOf(t)
    setQuote({
      quote: t,
      prefix: idx > 0 ? section.content.slice(Math.max(0, idx - 30), idx) : '',
      suffix: idx >= 0 ? section.content.slice(idx + t.length, idx + t.length + 30) : '',
    })
  }
  const send = async (body: string, q?: typeof quote) => {
    try {
      await api.comment(doc, section.key, body, q ?? undefined)
      toast.success('Comment sent: the agent will pick it up.')
      setCommenting(false)
      setQuote(null)
      setText('')
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e))
    }
  }
  const st = STATUS_ICON[section.status]
  const threads = Object.values(drafts.threads).filter(
    (t) => t.doc === doc && t.section === section.key && t.status === 'open',
  )
  return (
    <section
      data-section={section.key}
      aria-labelledby={`h-${section.key}`}
      tabIndex={-1}
      className={`group space-y-2 outline-none ${highlight === section.key ? 'rounded-md ring-2 ring-primary/40' : ''} ${change ? markerOf(change) : ''}`}
    >
      <div className="flex items-center gap-2">
        <st.icon className="size-4 shrink-0 text-muted-foreground" aria-label={st.label} />
        <h3 id={`h-${section.key}`} className="font-semibold">
          {section.heading}
        </h3>
        {threads.length > 0 && (
          <Badge variant="outline" title="Open comments">
            {threads.length} comment{threads.length > 1 ? 's' : ''}
          </Badge>
        )}
        {canEdit && !editing && (
          <Button
            variant="ghost"
            size="icon-xs"
            className="ml-auto opacity-60 group-hover:opacity-100 focus-visible:opacity-100"
            aria-label={`Edit ${section.heading}`}
            disabled={!!lockedElsewhere}
            title={lockedElsewhere ? 'Being edited elsewhere' : `Edit ${section.heading}`}
            onClick={onEdit}
          >
            <PencilIcon />
          </Button>
        )}
      </div>
      {lock && !editing && (
        <p className="text-xs text-muted-foreground" role="status">
          {mine
            ? "You're editing"
            : lock.holder.kind === 'user'
              ? "You're editing this in another tab"
              : 'Being edited'}
        </p>
      )}
      {change && !editing && (
        <p className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
          <span>
            {change.rewritten ? 'Rewritten' : 'Changed'} by {byWords(change.by, me)} ·{' '}
            {ago(change.at)}
          </span>
          <button
            type="button"
            className="text-primary hover:underline"
            aria-pressed={showDiff}
            onClick={() => setDiffOn(!showDiff)}
          >
            {showDiff ? 'Hide changes' : 'Show what changed'}
          </button>
        </p>
      )}
      {agentHere && !editing && (
        <p className="flex items-center gap-2 text-xs text-primary" role="status">
          <span className="size-2 animate-pulse rounded-full bg-primary" aria-hidden /> Agent is
          writing here…
        </p>
      )}
      {editing ? (
        <SectionEditor doc={doc} section={section} onClose={onClose} />
      ) : showDiff && change ? (
        <DiffText diff={change.diff} />
      ) : section.content.trim() ? (
        <div
          onMouseUp={pickQuote}
          onKeyUp={pickQuote}
          className={justChanged ? 'rounded-md bg-primary/5 p-1 transition-colors' : undefined}
        >
          {rule?.item_ref ? (
            <RefList content={section.content} options={refs} />
          ) : (
            <Rendered content={section.content} highlight={highlight} backlinks={backlinks} />
          )}
          {justChanged && <span className="sr-only">Changed by the agent</span>}
        </div>
      ) : (
        <div className="space-y-1 text-sm">
          <p className="text-muted-foreground">Not started</p>
          {rule?.guidance && <p className="text-muted-foreground/80 italic">{rule.guidance}</p>}
          <Button
            variant="link"
            size="sm"
            className="h-auto p-0"
            onClick={() => void send(`Please work on "${section.heading}".`)}
          >
            Ask the agent about this
          </Button>
        </div>
      )}
      {agentOnly && section.content.trim() && (
        <p className="text-xs text-muted-foreground">
          Written by the agent from the code; comment to ask for a change.
        </p>
      )}
      {linked.length > 0 && (
        <ul className="space-y-1">
          {linked.map(({ q, answered }) => (
            <li key={q.id}>
              <button
                type="button"
                className="text-left text-sm text-primary hover:underline"
                onClick={() => showQuestion(q.id)}
              >
                {answered ? 'Answered — the agent will add this: ' : 'Open question: '}
                {q.title} →
              </button>
            </li>
          ))}
        </ul>
      )}
      {(quote || commenting) && !editing && (
        <div className="space-y-2 rounded-md border p-2">
          {quote && (
            <p className="border-l-2 pl-2 text-xs text-muted-foreground italic">“{quote.quote}”</p>
          )}
          <Textarea
            aria-label="Your comment"
            placeholder="What should the agent know or change?"
            value={text}
            onChange={(e) => setText(e.target.value)}
            onFocus={() => setCommenting(true)}
          />
          <div className="flex gap-2">
            <Button size="sm" disabled={!text.trim()} onClick={() => void send(text.trim(), quote)}>
              <MessageSquarePlusIcon /> Comment
            </Button>
            <Button
              size="sm"
              variant="ghost"
              onClick={() => {
                setQuote(null)
                setCommenting(false)
              }}
            >
              Cancel
            </Button>
          </div>
        </div>
      )}
      {!quote && !commenting && !editing && (
        <div className="flex gap-1 opacity-0 group-hover:opacity-100 focus-within:opacity-100">
          {section.content.trim() && (
            <Button variant="ghost" size="xs" onClick={() => setCommenting(true)}>
              <MessageSquarePlusIcon /> Comment
            </Button>
          )}
          {section.rev > 0 && (
            <Button
              variant="ghost"
              size="xs"
              aria-label={`History of ${section.heading}`}
              onClick={onHistory}
            >
              <HistoryIcon /> History
            </Button>
          )}
        </div>
      )}
    </section>
  )
}

/** The margin marker of a section someone else changed: dashed for the agent, solid for a
 * person (patterned, not only coloured). */
function markerOf(c: SectionChange): string {
  const agent = c.by.some((a) => a.kind === 'agent')
  return `border-l-4 pl-3 ${agent ? 'border-dashed border-primary/70' : 'border-solid border-amber-500/80'}`
}

/** A JSON document (risk, checks, environment, plan) as plain sentences: never JSON. */
function ReadableJson({ content }: { content: string }) {
  let data: unknown = null
  try {
    data = content ? JSON.parse(content) : null
  } catch {
    return <p className="text-sm text-muted-foreground">This document isn't readable yet.</p>
  }
  if (data === null) return <p className="text-sm text-muted-foreground">Not started</p>
  return <div className="space-y-2 text-sm">{readable(data, 0)}</div>
}

const words = (k: string) => k.replace(/[_-]+/g, ' ').replace(/^./, (c) => c.toUpperCase())

function readable(v: unknown, depth: number): React.ReactNode {
  if (v === null || v === undefined) return <span className="text-muted-foreground">—</span>
  if (typeof v !== 'object') return <span>{String(v)}</span>
  if (Array.isArray(v))
    return (
      <ol className={depth ? 'ml-5 list-decimal space-y-1' : 'ml-5 list-decimal space-y-2'}>
        {v.map((x, i) => (
          <li key={i}>{readable(x, depth + 1)}</li>
        ))}
      </ol>
    )
  return (
    <dl className="space-y-1">
      {Object.entries(v as Record<string, unknown>).map(([k, x]) => (
        <div key={k} className={typeof x === 'object' && x !== null ? 'space-y-1' : 'flex gap-2'}>
          <dt className="font-medium">{words(k)}:</dt>
          <dd className={typeof x === 'object' && x !== null ? 'ml-4' : ''}>
            {readable(x, depth + 1)}
          </dd>
        </div>
      ))}
    </dl>
  )
}
