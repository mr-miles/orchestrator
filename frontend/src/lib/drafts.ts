/** The drafting workspace's data: types, the ``/api/changes/<cid>/drafts`` client and the reducer
 * that keeps the drafts view's state from the change stream's drafting events
 * (docs/drafting-workspace 11). The server is the source of truth: every write waits for its
 * reply or event, nothing is optimistic. */
import type { Who } from './api'

export type StageName = 'intent' | 'requirements' | 'spec'
export type StageStateName =
  'not_started' | 'drafting' | 'publishing' | 'awaiting_signoff' | 'accepted' | 'frozen'
export type Mode = 'explore' | 'draft_first'
export type SectionStatus = 'missing' | 'empty' | 'open' | 'done'

export interface ActorRef {
  kind: 'user' | 'agent' | 'system'
  id: string
  ticket?: string
  turn_id?: string
}

export interface StageView {
  stage: StageName
  state: StageStateName
  mode: Mode | null
  ticket_id: string | null
  needs_review: boolean
  progress: number
}

export interface DocSummary {
  doc: string
  title: string
  stage: StageName | null
  status: 'draft' | 'done' | 'missing'
  progress: number
}

export interface Overview {
  rev: number
  stages: StageView[]
  documents: DocSummary[]
  open_comments: number
  focus?: FocusInfo
}

export interface LockInfo {
  doc: string
  section: string
  holder: ActorRef
  expires_at: string
  client_id?: string
}

export interface FocusInfo {
  doc: string
  section: string
  turn_id?: string | null
  until: string
}

export interface Issue {
  level?: string
  code: string
  message: string
  section?: string | null
  doc?: string
}

export interface SectionView {
  key: string
  heading: string
  content: string
  hash: string
  rev: number
  last_actor: ActorRef | null
  status: SectionStatus
  linked_questions: string[]
  locked_by?: LockInfo
}

export interface Block {
  id: string
  title: string
}

export interface DocView {
  doc: string
  title: string
  rev: number
  blocks: Block[]
  sections: SectionView[]
  issues: Issue[]
  progress: number
}

export interface Option {
  value: string
  label: string
  description?: string
}

export interface Field {
  key: string
  label: string
  kind: 'text' | 'long_text' | 'number' | 'choice'
  options?: Option[]
  required?: boolean
}

export interface AnswerValue {
  value?: string
  values?: string[]
  text?: string
  fields?: Record<string, string>
  other_text?: string
  note?: string
}

export interface Question {
  id: string
  stage: StageName
  title: string
  body: string
  kind: 'single_choice' | 'multi_choice' | 'confirm' | 'free_text' | 'form'
  options?: Option[]
  allow_other?: boolean
  fields?: Field[]
  recommendation?: { answer: AnswerValue; why: string }
  depends_on?: string[]
  sections?: { doc: string; section: string; incorporated?: boolean }[]
  status: 'open' | 'settled' | 'out_of_scope' | 'withdrawn'
  not_sure?: boolean
  answer?: { value: AnswerValue; agreed_with_recommendation: boolean; by: string; at: string }
  note?: string
  raised_by: { kind: string; ref?: string }
  asked_at: string
  stale?: boolean
  hash: string
}

export interface Thread {
  thread: string
  doc: string
  section: string
  quote?: string | null
  prefix?: string | null
  suffix?: string | null
  status: 'open' | 'resolved'
  messages: { actor: ActorRef; text: string; at: string }[]
}

export interface FeedbackPoint {
  id: string
  text: string
  refs: string[]
  addressed: boolean
  note: string | null
}

export interface Feedback {
  path: string
  stage: StageName
  source: string
  points: FeedbackPoint[]
  at: string
}

export interface Activity {
  text: string
  doc?: string | null
  section?: string | null
  actor: ActorRef
  at: string
  turn_id?: string | null
}

export interface TurnState {
  stage: StageName
  ticket: string | null
  turn_id: string | null
  state: 'waking' | 'started' | 'progress' | 'finished' | 'failed'
  message?: string | null
  at: string
  /** a finished turn: what it changed, in plain words (10 § Turn summaries) */
  summary?: TurnSummary | null
}

export interface TurnSummary {
  headline: string
  docs: { doc: string | null; title: string; items: string[] }[]
}

/** A word diff of two versions' display text: ``eq`` and ``del`` spell the old one, ``eq`` and
 * ``ins`` the new. */
export type DiffPart = ['eq' | 'del' | 'ins', string]

export interface UndoCheck {
  ok: boolean
  reason?: string
}

export interface HistoryRecord extends ChangeRecord {
  label: string
  diff?: DiffPart[]
  rewritten?: boolean
  undo: UndoCheck
}

/** One agent turn, one person's editing session, or a stage event (10 § History). */
export interface HistoryGroup {
  kind: 'turn' | 'session' | 'event'
  actor: ActorRef
  turn_id: string | null
  from_rev: number
  to_rev: number
  started_at: string
  ended_at: string
  summary: TurnSummary
  records: HistoryRecord[]
  undo_turn?: UndoCheck
}

/** What someone else changed in a document since the viewer last looked (10 § Highlights). */
export interface SectionChange {
  key: string
  label: string
  rev: number
  at: string
  by: ActorRef[]
  diff: DiffPart[]
  rewritten: boolean
}

export interface Highlights {
  doc: string
  seen_rev: number | null
  rev: number
  sections: SectionChange[]
  removed: {
    block: string
    title: string
    change_id: string
    by: ActorRef
    at: string
    undo: UndoCheck
  }[]
}

/** What points at an item (09 § Navigating the linked chain): a citing reference list, or a
 * requirement's delta spec. */
export interface Backlink {
  doc: string
  section: string | null
  target: string | null
  label: string
}

export interface UndoResult {
  ok: true
  rev: number
  records: string[]
  issues: Issue[]
}

export interface ChangeRecord {
  id: string
  rev: number
  at: string
  actor: ActorRef
  doc: string | null
  section: string | null
  kind: string
  before?: string | null
  after?: string | null
  undo_of?: string
  detail?: Record<string, unknown> | null
}

export interface Snapshot {
  overview: Overview
  locks: LockInfo[]
  comments: Thread[]
  doc?: DocView | null
  questions?: Question[]
  feedback?: Feedback[]
}

/** The drafts view's state, built from the snapshot and patched by events. */
export interface DraftsState {
  overview: Overview | null
  docs: Record<string, DocView>
  locks: Record<string, LockInfo>
  focus: FocusInfo | null
  questions: Record<string, Question>
  threads: Record<string, Thread>
  feedback: Record<string, Feedback>
  activity: Activity[]
  turns: Partial<Record<StageName, TurnState>>
  /** finished turns' summaries, oldest first */
  summaries: TurnState[]
  /** the last change per document, for highlights (10) */
  changed: Record<string, { rev: number; sections: string[]; by: ActorRef; client_id?: string }>
}

export const EMPTY_DRAFTS: DraftsState = {
  overview: null,
  docs: {},
  locks: {},
  focus: null,
  questions: {},
  threads: {},
  feedback: {},
  activity: [],
  turns: {},
  summaries: [],
  changed: {},
}

export const lockKey = (doc: string, section: string) => `${doc}\u0000${section}`

export type DraftEvent =
  | { name: 'drafts_snapshot'; data: Snapshot }
  | {
      name: 'doc_changed'
      data: {
        doc: string
        title: string
        rev: number
        whole: boolean
        blocks: Block[]
        sections: SectionView[]
        issues: Issue[]
        progress: number
        changes: ChangeRecord[]
        client_id?: string
      }
    }
  | {
      name: 'doc_index'
      data: Pick<Overview, 'documents' | 'stages' | 'open_comments' | 'rev'>
    }
  | {
      name: 'lock_changed'
      data: {
        doc: string
        section: string
        holder?: ActorRef
        expires_at?: string
        client_id?: string
      }
    }
  | { name: 'focus_changed'; data: FocusInfo }
  | { name: 'question_added' | 'question_changed'; data: { question: Question } }
  | { name: 'comment_added' | 'comment_changed'; data: { thread: Thread } }
  | { name: 'activity'; data: Activity }
  | { name: 'turn_state'; data: TurnState }
  | { name: 'stage_state'; data: StageView }
  | { name: 'feedback_changed'; data: { feedback: Feedback } }

export const DRAFT_EVENTS: DraftEvent['name'][] = [
  'drafts_snapshot',
  'doc_changed',
  'doc_index',
  'lock_changed',
  'focus_changed',
  'question_added',
  'question_changed',
  'comment_added',
  'comment_changed',
  'activity',
  'turn_state',
  'stage_state',
  'feedback_changed',
]

const MAX_ACTIVITY = 300

const byKey = <T>(xs: T[], key: (x: T) => string) =>
  Object.fromEntries(xs.map((x) => [key(x), x])) as Record<string, T>

/** Apply one drafting event. A ``doc_changed`` for a document not open is kept only as its
 * highlight; the document is fetched when it opens. */
export function draftsReducer(s: DraftsState, e: DraftEvent): DraftsState {
  switch (e.name) {
    case 'drafts_snapshot': {
      const d = e.data
      return {
        ...EMPTY_DRAFTS,
        overview: d.overview,
        docs: d.doc ? { [d.doc.doc]: d.doc } : {},
        locks: byKey(d.locks, (l) => lockKey(l.doc, l.section)),
        focus: d.overview.focus ?? null,
        questions: byKey(d.questions ?? [], (q) => q.id),
        threads: byKey(d.comments, (t) => t.thread),
        feedback: byKey(d.feedback ?? [], (f) => f.path),
        // what was known before the reconnect stays useful (turns, activity)
        turns: s.turns,
        activity: s.activity,
        summaries: s.summaries,
      }
    }
    case 'doc_changed': {
      const d = e.data
      const old = s.docs[d.doc]
      const changed = {
        ...s.changed,
        [d.doc]: {
          rev: d.rev,
          sections: d.sections.map((x) => x.key),
          by: d.changes[d.changes.length - 1]?.actor ?? { kind: 'system', id: 'controller' },
          client_id: d.client_id,
        },
      }
      if (!old) return { ...s, changed }
      const patch = byKey(d.sections, (x) => x.key)
      const sections = d.whole ? d.sections : old.sections.map((x) => patch[x.key] ?? x)
      return {
        ...s,
        changed,
        docs: {
          ...s.docs,
          [d.doc]: {
            ...old,
            title: d.title,
            rev: d.rev,
            blocks: d.blocks,
            sections,
            issues: d.issues,
            progress: d.progress,
          },
        },
      }
    }
    case 'doc_index':
      return s.overview ? { ...s, overview: { ...s.overview, ...e.data } } : s
    case 'lock_changed': {
      const { doc, section, holder, expires_at, client_id } = e.data
      const locks = { ...s.locks }
      if (holder && expires_at)
        locks[lockKey(doc, section)] = { doc, section, holder, expires_at, client_id }
      else delete locks[lockKey(doc, section)]
      return { ...s, locks }
    }
    case 'focus_changed':
      return { ...s, focus: e.data }
    case 'question_added':
    case 'question_changed':
      return { ...s, questions: { ...s.questions, [e.data.question.id]: e.data.question } }
    case 'comment_added':
    case 'comment_changed':
      return { ...s, threads: { ...s.threads, [e.data.thread.thread]: e.data.thread } }
    case 'activity':
      return { ...s, activity: [...s.activity, e.data].slice(-MAX_ACTIVITY) }
    case 'turn_state': {
      const turns = { ...s.turns, [e.data.stage]: e.data }
      const d = e.data
      if (d.state !== 'finished' || !d.summary || !d.turn_id) return { ...s, turns }
      const summaries = [...s.summaries.filter((x) => x.turn_id !== d.turn_id), d].slice(-50)
      return { ...s, turns, summaries }
    }
    case 'stage_state': {
      if (!s.overview) return s
      const stages = s.overview.stages.map((x) =>
        x.stage === e.data.stage ? { ...x, ...e.data } : x,
      )
      return { ...s, overview: { ...s.overview, stages } }
    }
    case 'feedback_changed':
      return { ...s, feedback: { ...s.feedback, [e.data.feedback.path]: e.data.feedback } }
  }
}

/** A document fetched over REST joins the state (the stream keeps it current from then on). */
export function withDoc(s: DraftsState, doc: DocView): DraftsState {
  const old = s.docs[doc.doc]
  return old && old.rev > doc.rev ? s : { ...s, docs: { ...s.docs, [doc.doc]: doc } }
}

// ======================================================================== derived views
export const STAGES: StageName[] = ['intent', 'requirements', 'spec']
export const STAGE_LABEL: Record<StageName, string> = {
  intent: 'Intent',
  requirements: 'Requirements',
  spec: 'Spec',
}
export const STATE_LABEL: Record<StageStateName, string> = {
  not_started: 'Not started',
  drafting: 'Drafting',
  publishing: 'Publishing…',
  awaiting_signoff: 'Waiting for sign-off',
  accepted: 'Accepted',
  frozen: 'On hold while an earlier stage is revised',
}

/** The stage the person is most likely working on: the first one drafting, else the latest
 * started. */
export function currentStage(o: Overview | null): StageName {
  if (!o) return 'intent'
  const drafting = o.stages.find((s) => s.state === 'drafting' || s.state === 'publishing')
  if (drafting) return drafting.stage
  const started = o.stages.filter((s) => s.state !== 'not_started')
  return started[started.length - 1]?.stage ?? 'intent'
}

export const openQuestions = (s: DraftsState, stage?: StageName) =>
  Object.values(s.questions)
    .filter((q) => q.status === 'open' && (!stage || q.stage === stage))
    .sort(byQid)

export const settledQuestions = (s: DraftsState, stage?: StageName) =>
  Object.values(s.questions)
    .filter(
      (q) =>
        (q.status === 'settled' || q.status === 'out_of_scope') && (!stage || q.stage === stage),
    )
    .sort(byQid)

export function byQid(a: { id: string }, b: { id: string }) {
  return Number(a.id.slice(2)) - Number(b.id.slice(2))
}

export const isPlayback = (q: Question) => q.raised_by.ref === 'playback'

/** Who did it, in plain words. */
export function actorName(a: ActorRef | null | undefined, me?: string): string {
  if (!a) return 'someone'
  if (a.kind === 'user') return me && a.id === me ? 'You' : a.id
  if (a.kind === 'agent') return 'The agent'
  return 'Legion'
}

// ============================================================================ the API
export class DraftApiError extends Error {
  readonly code: string
  readonly data: Record<string, unknown>
  constructor(code: string, message: string, data: Record<string, unknown> = {}) {
    super(message)
    this.code = code
    this.data = data
  }
}

async function call<T>(method: string, path: string, body?: unknown, token = ''): Promise<T> {
  const init: RequestInit =
    method === 'GET'
      ? {}
      : {
          method,
          headers: { 'Content-Type': 'application/json', 'X-Operator-Token': token },
          body: JSON.stringify(body ?? {}),
        }
  const r = await fetch(path, init)
  const json = (r.headers.get('content-type') ?? '').includes('json')
  const data: unknown = json ? await r.json() : await r.text()
  if (!r.ok) {
    const err = (data as { error?: unknown } | null)?.error
    if (err && typeof err === 'object' && 'message' in err) {
      const e = err as { code?: string; message: string; data?: Record<string, unknown> }
      throw new DraftApiError(e.code ?? 'error', e.message, e.data ?? {})
    }
    throw new DraftApiError(
      'error',
      typeof err === 'string' ? err : 'Something went wrong. Try again.',
    )
  }
  return data as T
}

export interface EditorInfo {
  doc: string
  section: string
  hash: string
  rule: {
    format: 'prose' | 'list' | 'table' | 'choice' | 'technical'
    heading: string
    required: boolean
    editable: boolean
    guidance?: string
    columns?: { name: string; required?: boolean }[]
    enum?: string[]
    item_id?: string
    item_ref?: { doc: string; sections?: string[]; note?: string }
    min_items?: number
    max_items?: number
    author?: string
  }
  value: unknown
}

export interface WriteResult {
  ok: true
  rev: number
  hashes: Record<string, string>
  issues: Issue[]
  progress: number
}

export interface RefOption {
  id: string
  text: string
  doc: string
  section: string
}

/** The drafting API for one change, acting as ``who`` from browser tab ``clientId``. */
export function draftsApi(cid: string, who: Who, clientId: string) {
  const base = `/api/changes/${encodeURIComponent(cid)}/drafts`
  const enc = encodeURIComponent
  const me = { approver: who.approver, client_id: clientId }
  const post = <T>(path: string, body: Record<string, unknown> = {}) =>
    call<T>('POST', base + path, { ...me, ...body }, who.token)
  const sec = (doc: string, section: string) => `/docs/${enc(doc)}/sections/${enc(section)}`
  return {
    overview: () => call<Overview>('GET', base),
    doc: (doc: string) => call<DocView>('GET', `${base}/docs/${enc(doc)}`),
    schemaOf: (doc: string) =>
      call<{ doc: string; schema: string; rules: Record<string, unknown> }>(
        'GET',
        `${base}/docs/${enc(doc)}/schema`,
      ),
    editor: (doc: string, section: string) =>
      call<EditorInfo>('GET', `${base}${sec(doc, section)}/editor`),
    refs: (doc: string, section: string) =>
      call<{ options: RefOption[] }>('GET', `${base}/docs/${enc(doc)}/refs/${enc(section)}`),
    lock: (doc: string, section: string) => post<LockInfo>(`${sec(doc, section)}/lock`),
    unlock: (doc: string, section: string) =>
      call<{ ok: boolean }>('DELETE', `${base}${sec(doc, section)}/lock`, me, who.token),
    save: (
      doc: string,
      section: string,
      editor: unknown,
      ifHash: string | null,
      confirmedBy?: string,
    ) =>
      call<WriteResult>(
        'PUT',
        `${base}${sec(doc, section)}`,
        { ...me, editor, if_hash: ifHash, ...(confirmedBy ? { confirmed_by: confirmedBy } : {}) },
        who.token,
      ),
    addBlock: (doc: string, title: string) =>
      post<WriteResult & { id: string }>(`/docs/${enc(doc)}/blocks`, { title, fields: {} }),
    retireBlock: (doc: string, block: string, reason: string) =>
      call<WriteResult>(
        'DELETE',
        `${base}/docs/${enc(doc)}/blocks/${enc(block)}`,
        { ...me, reason },
        who.token,
      ),
    retitleBlock: (doc: string, block: string, title: string) =>
      call<WriteResult>(
        'PATCH',
        `${base}/docs/${enc(doc)}/blocks/${enc(block)}`,
        { ...me, title },
        who.token,
      ),
    comment: (
      doc: string,
      section: string,
      text: string,
      quote?: { quote: string; prefix: string; suffix: string },
    ) => post<{ thread: Thread }>('/comments', { doc, section, text, ...(quote ?? {}) }),
    reply: (thread: string, text: string) =>
      post<{ thread: Thread }>(`/comments/${enc(thread)}/reply`, { text }),
    resolve: (thread: string) => post<{ thread: Thread }>(`/comments/${enc(thread)}/resolve`),
    answer: (q: Question, answer: AnswerValue) =>
      post(`/interview/${enc(q.id)}/answer`, { answer, if_hash: q.hash }),
    agree: (q: Question, note?: string) =>
      post(`/interview/${enc(q.id)}/agree`, { if_hash: q.hash, ...(note ? { note } : {}) }),
    agreeAll: (qs: Question[]) =>
      post('/interview/agree-all', {
        questions: Object.fromEntries(qs.map((q) => [q.id, q.hash])),
      }),
    notSure: (q: Question, note?: string) =>
      post(`/interview/${enc(q.id)}/not-sure`, { if_hash: q.hash, ...(note ? { note } : {}) }),
    outOfScope: (q: Question, note?: string) =>
      post(`/interview/${enc(q.id)}/out-of-scope`, { if_hash: q.hash, ...(note ? { note } : {}) }),
    doneForNow: () => post('/interview/done-for-now'),
    leave: () => post('/interview/leave'),
    mode: (stage: StageName, mode: Mode) => post(`/stages/${stage}/mode`, { mode }),
    finalise: (stage: StageName) => post<{ note?: string }>(`/stages/${stage}/finalise`),
    reopen: (stage: StageName, reason?: string) =>
      post<{ note?: string }>(`/stages/${stage}/reopen`, reason ? { reason } : {}),
    // history, undo, restore, bookmarks (10)
    history: (q: { doc?: string; section?: string; beforeRev?: number } = {}) => {
      const p = new URLSearchParams()
      if (q.doc) p.set('doc', q.doc)
      if (q.section) p.set('section', q.section)
      if (q.beforeRev !== undefined) p.set('before_rev', String(q.beforeRev))
      const qs = p.toString()
      return call<{ groups: HistoryGroup[]; more: boolean; next_before_rev: number | null }>(
        'GET',
        `${base}/history/groups${qs ? `?${qs}` : ''}`,
      )
    },
    undoChange: (id: string) => post<UndoResult>(`/undo/change/${enc(id)}`),
    undoTurn: (turn: string) => post<UndoResult>(`/undo/turn/${enc(turn)}`),
    restore: (doc: string, section: string, rev: number) =>
      post<UndoResult>(`${sec(doc, section)}/restore`, { rev }),
    seen: (doc: string, rev: number) =>
      post<{ doc: string; seen_rev: number }>('/seen', { doc, rev }),
    bookmarks: () =>
      call<{ bookmarks: Record<string, number>; unread: string[] }>(
        'GET',
        `${base}/seen?viewer=${enc(who.approver)}`,
      ),
    highlights: (doc: string) =>
      call<Highlights>('GET', `${base}/docs/${enc(doc)}/highlights?viewer=${enc(who.approver)}`),
    backlinks: (doc: string) =>
      call<{ backlinks: Record<string, Backlink[]> }>('GET', `${base}/docs/${enc(doc)}/backlinks`),
    stageCheck: (stage: StageName) =>
      call<{ complete: boolean; issues: Issue[] }>('GET', `${base}/stages/${stage}/check`),
    base,
    me,
  }
}

export type DraftsApi = ReturnType<typeof draftsApi>

/** This browser tab's id: the server echoes it on events, so the tab knows its own edits. */
export const CLIENT_ID: string =
  typeof crypto !== 'undefined' && 'randomUUID' in crypto
    ? crypto.randomUUID()
    : `tab-${Math.random().toString(36).slice(2)}`
