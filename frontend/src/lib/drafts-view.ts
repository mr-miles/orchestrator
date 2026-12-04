/** The drafts view's plain helpers (no components): labels, display parsing, what a stage or
 * draft waits on. */
import type { AnswerValue, FocusInfo, Question, StageName, TurnState } from './drafts'

export const ID_RE = /^[A-Z][A-Z0-9]*-[1-9][0-9]*$/
const REF_LINE = /^- ([A-Z][A-Z0-9]*-[1-9][0-9]*)(?: — (.*))?$/

export interface RefItem {
  ref: string
  note: string | null
}

/** The items of a reference list (``- O-2 — note``), for display. */
export function refItems(content: string): RefItem[] {
  return content
    .split('\n')
    .map((l) => REF_LINE.exec(l.trim()))
    .filter((m): m is RegExpExecArray => m !== null)
    .map((m) => ({ ref: m[1] ?? '', note: m[2] ?? null }))
}

/** What an answer says, in plain words. */
export function answerText(q: Question, a: AnswerValue | undefined): string {
  if (!a) return ''
  const label = (v: string) =>
    v === 'other'
      ? (a.other_text ?? 'Something else')
      : (q.options?.find((o) => o.value === v)?.label ?? v)
  if (q.kind === 'confirm')
    return a.value === 'yes' ? 'Yes' : a.value === 'no' ? 'No' : (a.value ?? '')
  if (a.values) return a.values.map(label).join(', ')
  if (a.value) return label(a.value)
  if (a.text) return a.text
  if (a.fields)
    return Object.entries(a.fields)
      .map(([k, v]) => `${q.fields?.find((f) => f.key === k)?.label ?? k}: ${v}`)
      .join('; ')
  return ''
}

export interface RuleSection {
  key: string
  heading?: string
  label?: string
  format: string
  guidance?: string
  author?: string
  item_ref?: { doc: string }
  required?: boolean
}
export interface Rules {
  sections?: RuleSection[]
  repeat?: { id: string; noun?: string; fields: RuleSection[] }
  description?: string
}

/** The rule of a section key (a fixed section, or a block field ``REQ-4.statement``). */
export function ruleOf(rules: Rules | null, key: string): RuleSection | undefined {
  if (!rules) return undefined
  if (key.includes('.') && rules.repeat)
    return rules.repeat.fields.find((f) => f.key === key.split('.')[1])
  return rules.sections?.find((s) => s.key === key)
}

export const READ_ONLY_DOCS = new Set(['risk', 'oracle', 'environment', 'tickets'])
const TYPE_LABEL: Record<string, string> = {
  intent: 'Intent',
  requirements: 'Requirements',
  risk: 'Risk',
  spec: 'Spec',
  oracle: 'Checks',
  environment: 'Environment',
  tickets: 'Plan',
  notes: 'Notes',
}
export const typeLabel = (doc: string) =>
  doc.startsWith('specs/') ? 'Delta spec' : (TYPE_LABEL[doc] ?? doc)

/** The questions linked to a section: open ones, and answered ones the agent hasn't worked in
 * yet. */
export function linkedQuestions(
  questions: Record<string, Question>,
  doc: string,
  section: string,
): { q: Question; answered: boolean }[] {
  return Object.values(questions)
    .filter((q) => q.status === 'open' || q.status === 'settled')
    .flatMap((q) => {
      const ref = q.sections?.find((x) => x.doc === doc && x.section === section)
      if (!ref || ref.incorporated) return []
      return [{ q, answered: q.status === 'settled' }]
    })
}

/** The agent's state in plain words (09 § Activity and agent status): never its raw text. */
export function agentStatus(t: TurnState | undefined): { text: string; busy: boolean } {
  if (!t) return { text: 'Asleep', busy: false }
  switch (t.state) {
    case 'waking':
      return { text: 'Waking up…', busy: true }
    case 'started':
      return { text: 'Working', busy: true }
    case 'progress':
      return { text: t.message ? `Working: ${t.message}` : 'Working', busy: true }
    case 'finished':
      return { text: 'Done', busy: false }
    case 'failed':
      return { text: t.message ?? 'Something went wrong — retrying', busy: false }
  }
}

export interface DraftRow {
  change: string
  stage: StageName
  state: string
  progress: number
  open_questions: number
  open_feedback: number
  needs_review: boolean
  waiting:
    'questions' | 'finalise' | 'agent' | 'publishing' | 'awaiting_signoff' | 'accepted' | 'frozen'
  rev: number
}

/** What a draft waits on, in plain words; ``you``: it waits for the person. */
export function waitingText(d: DraftRow): { text: string; you: boolean } {
  switch (d.waiting) {
    case 'questions':
      return {
        text: `Waiting for you: ${d.open_questions} question${d.open_questions === 1 ? '' : 's'}`,
        you: true,
      }
    case 'finalise':
      return { text: 'Ready to finalise', you: true }
    case 'agent':
      return { text: 'Agent working', you: false }
    case 'publishing':
      return { text: 'Publishing', you: false }
    case 'awaiting_signoff':
      return { text: 'Waiting for sign-off', you: true }
    case 'accepted':
      return { text: 'Accepted', you: false }
    case 'frozen':
      return { text: 'On hold while an earlier stage is revised', you: false }
  }
}

/** Whether the agent's "writing here" marker is live on a section. */
export function focusLive(f: FocusInfo | null | undefined, doc: string, section: string): boolean {
  return !!f && f.doc === doc && f.section === section && Date.parse(f.until) > Date.now()
}
