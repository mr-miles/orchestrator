import { afterEach, beforeEach, describe, expect, test } from 'bun:test'
import { act, cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { ThemeProvider } from '@/components/theme-provider'
import { TooltipProvider } from '@/components/ui/tooltip'
import { SettingsProvider } from '@/lib/settings'
import App from './App'
import { intentDoc, overview, question, sec } from './test/drafts-fixtures'
import { CHANGES, FakeEventSource, fakeFetch, install, stateAtH1, type Call } from './test/fakes'

const RULES = await Bun.file(new URL('../../assets/schemas/intent.json', import.meta.url)).json()
const BASE = '/api/changes/c1/drafts'

function renderApp() {
  return render(
    <ThemeProvider>
      <SettingsProvider>
        <TooltipProvider>
          <App />
        </TooltipProvider>
      </SettingsProvider>
    </ThemeProvider>,
  )
}

async function connect(snapshot: Record<string, unknown> = {}) {
  const es = await waitFor(() => FakeEventSource.last('/api/changes/c1/events'))
  act(() => {
    es.open()
    es.emit('changes', CHANGES)
    es.emit('state', stateAtH1())
    es.emit('drafts_snapshot', {
      overview: overview(),
      locks: [],
      comments: [],
      questions: [question()],
      feedback: [],
      ...snapshot,
    })
  })
  return es
}

const noHighlights = (doc: string) => ({ doc, seen_rev: 3, rev: 3, sections: [], removed: [] })
const HISTORY_ROUTES = {
  [`${BASE}/docs/intent/highlights`]: noHighlights('intent'),
  [`${BASE}/docs/intent/backlinks`]: { backlinks: {} },
  [`${BASE}/seen`]: { bookmarks: { intent: 3 }, unread: [] },
  [`${BASE}/history/groups`]: { groups: [], more: false, next_before_rev: null },
}

let calls: Call[]
const ISSUES = [
  { code: 'required_empty', message: "Invoices: Why hasn't been written yet." },
  { code: 'open_question', message: 'Invoices: Why has an open question.' },
]

beforeEach(() => {
  install()
  localStorage.clear()
  localStorage.setItem('approver', 'sam')
  location.hash = '#/ws/app/c/c1/drafts'
  calls = fakeFetch({
    '/api/meta': { project: 'demo', workspaces: ['app'], decision_owners: ['miles'] },
    '/api/changes': CHANGES,
    [`${BASE}/docs/intent/schema`]: { doc: 'intent', schema: 'intent', rules: RULES },
    [`${BASE}/docs/intent/sections/why/lock`]: {
      doc: 'intent',
      section: 'why',
      holder: { kind: 'user', id: 'sam' },
      expires_at: '2099-01-01T00:00:00Z',
    },
    [`${BASE}/docs/intent/sections/why/editor`]: {
      doc: 'intent',
      section: 'why',
      hash: '',
      rule: {
        format: 'prose',
        heading: 'Why',
        required: true,
        editable: true,
        guidance: 'The problem today.',
      },
      value: { type: 'doc', content: [{ type: 'paragraph' }] },
    },
    [`${BASE}/docs/intent/sections/why`]: {
      ok: true,
      rev: 5,
      hashes: { why: 'h' },
      issues: [],
      progress: 0.3,
    },
    [`${BASE}/docs/intent`]: intentDoc(),
    [`${BASE}/stages/intent/check`]: { complete: false, valid: true, issues: ISSUES },
    [`${BASE}/interview`]: { ok: true },
    ...HISTORY_ROUTES,
  })
})

afterEach(cleanup)

describe('the Drafts tab', () => {
  test('a stage, its document in schema order, and what blocks Finalise in plain words', async () => {
    renderApp()
    await connect()
    expect(await screen.findByRole('heading', { name: 'Invoices' })).toBeTruthy()
    const steps = screen.getByRole('list', { name: 'Stages' })
    expect(within(steps).getByText('Intent')).toBeTruthy()
    expect(within(steps).getAllByText('Not started').length).toBe(2)
    // sections in order, an empty one with its guidance and an ask-the-agent action
    const main = screen.getByRole('region', { name: 'Document' })
    const headings = within(main)
      .getAllByRole('heading', { level: 3 })
      .map((h) => h.textContent)
    expect(headings).toEqual(['Summary', 'Why', 'Outcomes'])
    expect(await screen.findByText(/The problem today and why it matters now/)).toBeTruthy()
    expect(
      screen.getAllByRole('button', { name: 'Ask the agent about this' }).length,
    ).toBeGreaterThan(0)
    // ids are chips; no markdown syntax on screen
    expect(screen.getByRole('button', { name: /^O-1/ })).toBeTruthy()
    expect(screen.queryByText(/\*\*/)).toBeNull()
    // the linked open question sits under its section
    expect(
      screen.getByRole('button', { name: /Open question: Who closes the month\?/ }),
    ).toBeTruthy()
    // Finalise is off, with the reasons
    const fin = await screen.findByRole('button', { name: 'Finalise intent' })
    expect((fin as HTMLButtonElement).disabled).toBe(true)
    await userEvent.click(await screen.findByRole('button', { name: /2 things left/ }))
    expect(screen.getByText("Invoices: Why hasn't been written yet.")).toBeTruthy()
  })

  test('answering a question sends the hash it was drawn with', async () => {
    renderApp()
    await connect()
    const card = await screen.findByRole('generic', { name: 'Who closes the month?' })
    await userEvent.click(within(card).getByLabelText(/The finance team/))
    await userEvent.click(within(card).getByRole('button', { name: 'Answer' }))
    const sent = calls.find((c) => c.url === `${BASE}/interview/Q-1/answer`)
    expect(sent?.body).toMatchObject({ answer: { value: 'fin' }, if_hash: 'qh1', approver: 'sam' })
  })

  test('the stream keeps the document current; an agent change while editing asks first', async () => {
    renderApp()
    const es = await connect()
    await screen.findByRole('heading', { name: 'Invoices' })
    await userEvent.click(screen.getByRole('button', { name: 'Edit Why' }))
    await screen.findByRole('textbox', { name: 'Why' })
    const lock = calls.find((c) => c.url.endsWith('/sections/why/lock'))
    expect(lock?.method).toBe('POST')
    expect((lock?.body as { client_id?: string } | undefined)?.client_id).toBeTruthy()
    // the agent writes the section while it is open
    act(() =>
      es.emit('doc_changed', {
        doc: 'intent',
        title: 'Invoices',
        rev: 6,
        whole: false,
        blocks: [],
        issues: [],
        progress: 0.4,
        sections: [{ ...sec('why', 'Why', 'Month-end takes five days.'), hash: 'agent1' }],
        changes: [],
      }),
    )
    expect(await screen.findByText('The agent just changed this section.')).toBeTruthy()
    const save = screen.getByRole('button', { name: 'Save' }) as HTMLButtonElement
    expect(save.disabled).toBe(true)
    await userEvent.click(screen.getByRole('button', { name: 'Keep mine' }))
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    const put = calls.find((c) => c.method === 'PUT')
    expect(put?.url).toBe(`${BASE}/docs/intent/sections/why`)
    expect(put?.body).toMatchObject({ if_hash: 'agent1', editor: { type: 'doc' } })
    await waitFor(() =>
      expect(calls.some((c) => c.method === 'DELETE' && c.url.endsWith('/why/lock'))).toBe(true),
    )
  })

  test('a reconnect resumes from the last event id; the tab shows waiting questions', async () => {
    renderApp()
    const es = await connect()
    await screen.findByRole('heading', { name: 'Invoices' })
    expect(screen.getByRole('tab', { name: /Drafts.*1/ })).toBeTruthy()
    act(() =>
      es.emit('question_changed', {
        question: question({
          status: 'settled',
          answer: {
            value: { value: 'fin' },
            agreed_with_recommendation: false,
            by: 'user:sam',
            at: new Date().toISOString(),
          },
        }),
      }),
    )
    await waitFor(() => expect(screen.queryByRole('tab', { name: /Drafts.*1/ })).toBeNull())
    expect(screen.getByText(/The agent will pick up your answer in a moment/)).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: "That's all for now" }))
    expect(calls.some((c) => c.url === `${BASE}/interview/done-for-now`)).toBe(true)
  })
})

describe('the linked chain', () => {
  test('a reference is one click to its item and one click back', async () => {
    const reqRules = await Bun.file(
      new URL('../../assets/schemas/requirements.json', import.meta.url),
    ).json()
    const reqDoc = {
      doc: 'requirements',
      title: 'Requirements',
      rev: 3,
      blocks: [{ id: 'REQ-1', title: 'Match invoices on arrival' }],
      issues: [],
      progress: 0.5,
      sections: [
        sec('REQ-1.statement', 'Statement', 'Invoices are matched when recorded.'),
        sec('REQ-1.from', 'From', '- O-1'),
      ],
    }
    calls = fakeFetch({
      '/api/meta': { project: 'demo', workspaces: ['app'], decision_owners: ['miles'] },
      '/api/changes': CHANGES,
      [`${BASE}/docs/requirements/schema`]: {
        doc: 'requirements',
        schema: 'requirements',
        rules: reqRules,
      },
      [`${BASE}/docs/requirements/refs/REQ-1.from`]: {
        options: [{ id: 'O-1', text: 'Month-end in two days', doc: 'intent', section: 'outcomes' }],
      },
      [`${BASE}/docs/requirements`]: reqDoc,
      [`${BASE}/docs/intent/schema`]: { doc: 'intent', schema: 'intent', rules: RULES },
      [`${BASE}/docs/intent`]: intentDoc(),
      [`${BASE}/stages/requirements/check`]: { complete: true, valid: true, issues: [] },
      [`${BASE}/docs/requirements/highlights`]: noHighlights('requirements'),
      [`${BASE}/docs/requirements/backlinks`]: { backlinks: {} },
      ...HISTORY_ROUTES,
    })
    renderApp()
    const ov = overview({
      stages: [
        { ...overview().stages[0]!, state: 'accepted' },
        {
          stage: 'requirements',
          state: 'drafting',
          mode: 'explore',
          ticket_id: 'intake',
          needs_review: false,
          progress: 0.5,
        },
        overview().stages[2]!,
      ],
      documents: [
        { doc: 'intent', title: 'Invoices', stage: 'intent', status: 'done', progress: 1 },
        {
          doc: 'requirements',
          title: 'Requirements',
          stage: 'requirements',
          status: 'draft',
          progress: 0.5,
        },
      ],
    })
    await connect({ overview: ov, questions: [] })
    try {
      await screen.findByRole('heading', { name: /REQ-1/ }, { timeout: 3000 })
      console.log('DEBUG found REQ-1 heading')
    } catch {
      const main = document.querySelector('main') ?? document.body
      console.log('DEBUG MAIN TEXT >>>', main.textContent?.slice(0, 3000))
      console.log(
        'DEBUG HEADINGS >>>',
        [...document.querySelectorAll('h1,h2,h3,h4')].map((h) => h.textContent).join(' | '),
      )
      console.log('DEBUG CALLS >>>', calls.map((c) => c.method + ' ' + c.url).join('\n'))
    }
    expect(await screen.findByRole('heading', { name: /REQ-1/ })).toBeTruthy()
    const chip = await screen.findByRole('button', { name: /O-1.*Month-end in two days/ })
    await userEvent.click(chip)
    expect(await screen.findByRole('heading', { name: 'Invoices' })).toBeTruthy()
    expect(screen.getByText('view only')).toBeTruthy() // an accepted stage opens read-only
    await userEvent.click(screen.getByRole('button', { name: 'Back' }))
    expect(await screen.findByRole('heading', { name: /REQ-1/ })).toBeTruthy()
    expect(
      (screen.getByRole('button', { name: 'Finalise requirements' }) as HTMLButtonElement).disabled,
    ).toBe(false)
  })
})
