import { afterEach, beforeEach, describe, expect, test } from 'bun:test'
import { act, cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { ThemeProvider } from '@/components/theme-provider'
import { TooltipProvider } from '@/components/ui/tooltip'
import type { HistoryGroup, Highlights } from '@/lib/drafts'
import { SettingsProvider } from '@/lib/settings'
import App from './App'
import { intentDoc, overview, sec } from './test/drafts-fixtures'
import { CHANGES, FakeEventSource, fakeFetch, install, stateAtH1, type Call } from './test/fakes'

const RULES = await Bun.file(new URL('../../assets/schemas/intent.json', import.meta.url)).json()
const BASE = '/api/changes/c1/drafts'
const AGENT = { kind: 'agent' as const, id: 'explorer', turn_id: 't2' }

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

async function connect() {
  const es = await waitFor(() => FakeEventSource.last('/api/changes/c1/events'))
  act(() => {
    es.open()
    es.emit('changes', CHANGES)
    es.emit('state', stateAtH1())
    es.emit('drafts_snapshot', {
      overview: overview({ rev: 9 }),
      locks: [],
      comments: [],
      questions: [],
      feedback: [],
    })
  })
  return es
}

const HIGHLIGHTS: Highlights = {
  doc: 'intent',
  seen_rev: 5,
  rev: 9,
  sections: [
    {
      key: 'summary',
      label: 'Summary',
      rev: 8,
      at: new Date().toISOString(),
      by: [{ kind: 'agent', id: 'explorer' }],
      diff: [
        ['eq', 'Month-end takes '],
        ['del', 'five'],
        ['ins', 'three'],
        ['eq', ' days.'],
      ],
      rewritten: false,
    },
  ],
  removed: [
    {
      block: 'O-9',
      title: 'Paperless',
      change_id: 'dc_9',
      by: { kind: 'agent', id: 'explorer' },
      at: new Date().toISOString(),
      undo: { ok: true },
    },
  ],
}

const GROUP: HistoryGroup = {
  kind: 'turn',
  actor: AGENT,
  turn_id: 't2',
  from_rev: 7,
  to_rev: 8,
  started_at: new Date().toISOString(),
  ended_at: new Date().toISOString(),
  summary: {
    headline: 'Agent changed 1 document',
    docs: [{ doc: 'intent', title: 'Invoices', items: ['Summary edited', 'Why written'] }],
  },
  undo_turn: { ok: true },
  records: [
    {
      id: 'dc_8',
      rev: 8,
      at: new Date().toISOString(),
      actor: AGENT,
      doc: 'intent',
      section: 'summary',
      kind: 'section_set',
      before: 'Month-end takes five days.',
      after: 'Month-end takes three days.',
      label: 'Summary',
      diff: HIGHLIGHTS.sections[0]!.diff,
      rewritten: false,
      undo: { ok: true },
    },
    {
      id: 'dc_7',
      rev: 7,
      at: new Date().toISOString(),
      actor: AGENT,
      doc: 'intent',
      section: 'why',
      kind: 'section_set',
      before: null,
      after: 'Because.',
      label: 'Why',
      diff: [['ins', 'Because.']],
      rewritten: false,
      undo: {
        ok: false,
        reason: 'This has changed since. Open History to restore an older version.',
      },
    },
  ],
}

let calls: Call[]
beforeEach(() => {
  install()
  localStorage.clear()
  localStorage.setItem('approver', 'sam')
  location.hash = '#/ws/app/c/c1/drafts'
  window.confirm = () => true
  calls = fakeFetch({
    '/api/meta': { project: 'demo', workspaces: ['app'], decision_owners: ['miles'] },
    '/api/changes': CHANGES,
    [`${BASE}/docs/intent/schema`]: { doc: 'intent', schema: 'intent', rules: RULES },
    [`${BASE}/docs/intent/highlights`]: HIGHLIGHTS,
    [`${BASE}/docs/intent`]: intentDoc({
      rev: 9,
      sections: [
        sec('summary', 'Summary', 'Month-end takes three days.'),
        sec('why', 'Why', 'Because.'),
        sec('outcomes', 'Outcomes', '- **O-1** Month-end in two days'),
      ],
    }),
    [`${BASE}/seen`]: { bookmarks: { intent: 5 }, unread: ['intent'] },
    [`${BASE}/history/groups`]: { groups: [GROUP], more: false, next_before_rev: null },
    [`${BASE}/undo`]: { ok: true, rev: 10, records: ['dc_10'], issues: [] },
    [`${BASE}/docs/intent/sections/summary/restore`]: {
      ok: true,
      rev: 10,
      records: [],
      issues: [],
    },
    [`${BASE}/stages/intent/check`]: { complete: false, valid: true, issues: [] },
    [`${BASE}/docs/intent/backlinks`]: {
      backlinks: {
        'O-1': [{ doc: 'requirements', section: 'REQ-1.from', target: 'REQ-1', label: 'REQ-1' }],
      },
    },
  })
})

afterEach(cleanup)

const posted = (path: string) =>
  calls.filter((c) => c.method === 'POST' && c.url === `${BASE}${path}`)

describe('what changed since you last looked', () => {
  test('a marker and word diff per changed section, removed items to restore, then Done', async () => {
    renderApp()
    await connect()
    const bar = await screen.findByRole('region', { name: 'Changes since you last looked' })
    expect(within(bar).getByText('Changes since you last looked (2)')).toBeTruthy()
    expect(screen.getByText(/Changed by the agent · just now/)).toBeTruthy()
    // the word diff, with what was removed and added said in words
    const del = screen.getByText('five', { selector: 'del' })
    expect(del.textContent).toBe('removed: five')
    expect(screen.getByText('three', { selector: 'ins' }).textContent).toBe('added: three')
    await userEvent.click(screen.getByRole('button', { name: 'Hide changes' }))
    expect(screen.queryByText('five', { selector: 'del' })).toBeNull()
    // a removed item, restorable
    expect(screen.getByText(/Removed:/).textContent).toContain('O-9')
    await userEvent.click(screen.getByRole('button', { name: 'Restore' }))
    expect(posted('/undo/change/dc_9').length).toBe(1)
    // Done: the bookmark moves to the version shown, the marks go
    await userEvent.click(within(bar).getByRole('button', { name: 'Done' }))
    const seen = posted('/seen')
    expect(seen[seen.length - 1]?.body).toMatchObject({ doc: 'intent', rev: 9, approver: 'sam' })
    expect(screen.queryByRole('region', { name: 'Changes since you last looked' })).toBeNull()
    expect(screen.queryByText(/Changed by the agent/)).toBeNull()
  })
})

describe('History', () => {
  test('groups by turn with a summary; undo a change, a turn, or restore a version', async () => {
    renderApp()
    await connect()
    await screen.findByRole('heading', { name: 'Invoices' })
    await userEvent.click(screen.getByRole('button', { name: 'History' }))
    const list = await screen.findByRole('list', { name: 'Changes' })
    expect(within(list).getByText('Summary edited · Why written')).toBeTruthy()
    await userEvent.click(within(list).getByRole('button', { name: 'Undo turn' }))
    expect(posted('/undo/turn/t2').length).toBe(1)
    // the records, each with its before/after and Undo (off when it can't apply)
    await userEvent.click(within(list).getByRole('button', { expanded: false }))
    expect(within(list).getAllByText('three', { selector: 'ins' }).length).toBe(1)
    await userEvent.click(within(list).getByRole('button', { name: 'Undo: Summary' }))
    expect(posted('/undo/change/dc_8').length).toBe(1)
    const why = within(list).getByRole('button', { name: 'Undo: Why' }) as HTMLButtonElement
    expect(why.disabled).toBe(true)
    expect(why.title).toContain('This has changed since')
    await userEvent.click(within(list).getAllByRole('button', { name: 'Restore this version' })[0]!)
    expect(posted('/docs/intent/sections/summary/restore')[0]?.body).toMatchObject({ rev: 8 })
  })

  test("a finished turn's summary shows in Activity, with Undo this turn", async () => {
    renderApp()
    const es = await connect()
    await screen.findByRole('heading', { name: 'Invoices' })
    act(() =>
      es.emit('turn_state', {
        stage: 'intent',
        ticket: 'explore',
        turn_id: 't2',
        state: 'finished',
        at: new Date().toISOString(),
        summary: GROUP.summary,
      }),
    )
    await userEvent.click(screen.getByRole('tab', { name: 'Activity' }))
    const card = await screen.findByLabelText('What the agent changed')
    expect(within(card).getByText('Agent changed 1 document')).toBeTruthy()
    expect(within(card).getByText(/Summary edited · Why written/)).toBeTruthy()
    await userEvent.click(within(card).getByRole('button', { name: 'Undo this turn' }))
    await waitFor(() => expect(posted('/undo/turn/t2').length).toBe(1))
  })
})

describe('the linked chain, backwards', () => {
  test('an intent item says which requirements use it, one click away', async () => {
    renderApp()
    await connect()
    await screen.findByRole('button', { name: /^O-1/ })
    const item = () => screen.getByRole('button', { name: /^O-1/ }).closest('li')!
    await waitFor(() => expect(item().textContent).toContain('Used by REQ-1'))
    await userEvent.click(within(item()).getByRole('button', { name: 'REQ-1' }))
    await waitFor(() => expect(calls.some((c) => c.url === `${BASE}/docs/requirements`)).toBe(true))
  })
})
