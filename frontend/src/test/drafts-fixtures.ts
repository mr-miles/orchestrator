import type { DocView, Overview, Question } from '@/lib/drafts'

export const overview = (over: Partial<Overview> = {}): Overview => ({
  rev: 3,
  stages: [
    {
      stage: 'intent',
      state: 'drafting',
      mode: 'explore',
      ticket_id: 'explore',
      needs_review: false,
      progress: 0.2,
    },
    {
      stage: 'requirements',
      state: 'not_started',
      mode: null,
      ticket_id: null,
      needs_review: false,
      progress: 0,
    },
    {
      stage: 'spec',
      state: 'not_started',
      mode: null,
      ticket_id: null,
      needs_review: false,
      progress: 0,
    },
  ],
  documents: [
    { doc: 'intent', title: 'Invoices', stage: 'intent', status: 'draft', progress: 0.2 },
  ],
  open_comments: 0,
  ...over,
})

export const intentDoc = (over: Partial<DocView> = {}): DocView => ({
  doc: 'intent',
  title: 'Invoices',
  rev: 3,
  blocks: [],
  issues: [],
  progress: 0.2,
  sections: [
    sec('summary', 'Summary', 'Make invoices less painful.'),
    sec('why', 'Why', ''),
    sec('outcomes', 'Outcomes', '- **O-1** Month-end in two days'),
  ],
  ...over,
})

export function sec(key: string, heading: string, content: string) {
  return {
    key,
    heading,
    content,
    hash: content ? `h-${key}-${content.length}` : '',
    rev: 1,
    last_actor: content ? { kind: 'agent' as const, id: 'explorer' } : null,
    status: content ? ('done' as const) : ('missing' as const),
    linked_questions: [],
  }
}

export const question = (over: Partial<Question> = {}): Question => ({
  id: 'Q-1',
  stage: 'intent',
  title: 'Who closes the month?',
  body: 'Who runs month-end today?',
  kind: 'single_choice',
  options: [
    { value: 'ops', label: 'The ops lead' },
    { value: 'fin', label: 'The finance team' },
  ],
  status: 'open',
  raised_by: { kind: 'explorer' },
  asked_at: '2026-12-01T10:00:00Z',
  sections: [{ doc: 'intent', section: 'why' }],
  hash: 'qh1',
  ...over,
})
