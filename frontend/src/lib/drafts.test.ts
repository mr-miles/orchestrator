import { describe, expect, test } from 'bun:test'
import {
  currentStage,
  draftsReducer,
  EMPTY_DRAFTS,
  lockKey,
  openQuestions,
  withDoc,
  type DraftEvent,
  type DraftsState,
} from './drafts'
import {
  ago,
  answerText,
  byWords,
  focusLive,
  linkedQuestions,
  refItems,
  waitingText,
} from './drafts-view'
import { intentDoc, overview, question, sec } from '@/test/drafts-fixtures'

const run = (s: DraftsState, ...evs: DraftEvent[]) => evs.reduce(draftsReducer, s)

describe('the drafts state', () => {
  test('a snapshot resets it; a reconnect keeps turns and activity', () => {
    const s = run(
      EMPTY_DRAFTS,
      {
        name: 'drafts_snapshot',
        data: {
          overview: overview(),
          locks: [],
          comments: [],
          doc: intentDoc(),
          questions: [question()],
        },
      },
      {
        name: 'turn_state',
        data: {
          stage: 'intent',
          ticket: 'explore',
          turn_id: null,
          state: 'waking',
          at: '2026-12-01T10:00:00Z',
        },
      },
    )
    expect(s.docs.intent?.title).toBe('Invoices')
    expect(openQuestions(s, 'intent').map((q) => q.id)).toEqual(['Q-1'])
    const again = draftsReducer(s, {
      name: 'drafts_snapshot',
      data: { overview: overview(), locks: [], comments: [] },
    })
    expect(again.docs).toEqual({})
    expect(again.turns.intent?.state).toBe('waking')
  })

  test('doc_changed patches the sections it carries, or the whole document', () => {
    let s = withDoc({ ...EMPTY_DRAFTS, overview: overview() }, intentDoc())
    s = draftsReducer(s, {
      name: 'doc_changed',
      data: {
        doc: 'intent',
        title: 'Invoices',
        rev: 4,
        whole: false,
        blocks: [],
        issues: [],
        progress: 0.4,
        sections: [sec('why', 'Why', 'Month-end takes five days.')],
        changes: [
          {
            id: 'dc_1',
            rev: 4,
            at: '',
            actor: { kind: 'agent', id: 'explorer' },
            doc: 'intent',
            section: 'why',
            kind: 'section_set',
          },
        ],
      },
    })
    const d = s.docs.intent!
    expect(d.sections.map((x) => x.key)).toEqual(['summary', 'why', 'outcomes'])
    expect(d.sections[1]?.content).toBe('Month-end takes five days.')
    expect(d.progress).toBe(0.4)
    expect(s.changed.intent).toMatchObject({ rev: 4, sections: ['why'], by: { kind: 'agent' } })
    // an older fetch doesn't overwrite what the stream already moved on
    expect(withDoc(s, intentDoc({ rev: 2 })).docs.intent?.rev).toBe(4)
    // a document not open: only its highlight
    const other = draftsReducer(s, {
      name: 'doc_changed',
      data: {
        doc: 'notes',
        title: 'Notes',
        rev: 5,
        whole: true,
        blocks: [],
        issues: [],
        progress: 1,
        sections: [],
        changes: [],
      },
    })
    expect(other.docs.notes).toBeUndefined()
    expect(other.changed.notes?.rev).toBe(5)
  })

  test('locks, focus, questions, comments, stages and feedback', () => {
    let s: DraftsState = { ...EMPTY_DRAFTS, overview: overview() }
    s = run(
      s,
      {
        name: 'lock_changed',
        data: {
          doc: 'intent',
          section: 'why',
          holder: { kind: 'user', id: 'sam' },
          expires_at: 'x',
          client_id: 't1',
        },
      },
      { name: 'question_added', data: { question: question() } },
      { name: 'question_changed', data: { question: question({ status: 'settled' }) } },
      {
        name: 'comment_added',
        data: {
          thread: { thread: 'c-1', doc: 'intent', section: 'why', status: 'open', messages: [] },
        },
      },
      { name: 'stage_state', data: { ...overview().stages[0]!, state: 'publishing' } },
      {
        name: 'feedback_changed',
        data: {
          feedback: {
            path: 'feedback/intent-1.md',
            stage: 'intent',
            source: 'intake',
            points: [],
            at: '',
          },
        },
      },
    )
    expect(s.locks[lockKey('intent', 'why')]?.client_id).toBe('t1')
    expect(s.questions['Q-1']?.status).toBe('settled')
    expect(s.threads['c-1']?.status).toBe('open')
    expect(s.overview?.stages[0]?.state).toBe('publishing')
    expect(Object.keys(s.feedback)).toEqual(['feedback/intent-1.md'])
    s = draftsReducer(s, { name: 'lock_changed', data: { doc: 'intent', section: 'why' } })
    expect(s.locks).toEqual({})
    expect(currentStage(s.overview)).toBe('intent')
  })
})

describe('the drafts helpers', () => {
  test('reference lists, answers, links and waiting words', () => {
    expect(refItems('- O-1\n- S-2 — the late case\nnot an item')).toEqual([
      { ref: 'O-1', note: null },
      { ref: 'S-2', note: 'the late case' },
    ])
    const q = question()
    expect(answerText(q, { value: 'fin' })).toBe('The finance team')
    expect(answerText(question({ kind: 'confirm' }), { value: 'yes' })).toBe('Yes')
    expect(answerText(q, { value: 'other', other_text: 'An agency' })).toBe('An agency')
    expect(linkedQuestions({ 'Q-1': q }, 'intent', 'why')).toEqual([{ q, answered: false }])
    const done = question({
      status: 'settled',
      sections: [{ doc: 'intent', section: 'why', incorporated: true }],
    })
    expect(linkedQuestions({ 'Q-1': done }, 'intent', 'why')).toEqual([])
    expect(
      waitingText({
        change: 'c1',
        stage: 'intent',
        state: 'drafting',
        progress: 0.5,
        open_questions: 3,
        open_feedback: 0,
        needs_review: false,
        waiting: 'questions',
        rev: 1,
      }),
    ).toEqual({ text: 'Waiting for you: 3 questions', you: true })
    const later = new Date(Date.now() + 60_000).toISOString()
    expect(focusLive({ doc: 'intent', section: 'why', until: later }, 'intent', 'why')).toBe(true)
    expect(
      focusLive({ doc: 'intent', section: 'why', until: '2020-01-01T00:00:00Z' }, 'intent', 'why'),
    ).toBe(false)
  })
})

describe('history in the drafts state', () => {
  test("a finished turn's summary is kept, once per turn, across a reconnect", () => {
    const summary = { headline: 'Agent changed 1 document', docs: [] }
    const turn = (state: 'finished' | 'started', at: string) => ({
      name: 'turn_state' as const,
      data: { stage: 'intent' as const, ticket: 'explore', turn_id: 't1', state, at, summary },
    })
    let s = run(EMPTY_DRAFTS, turn('started', 'a'), turn('finished', 'b'), turn('finished', 'c'))
    expect(s.summaries.map((t) => t.at)).toEqual(['c'])
    s = draftsReducer(s, {
      name: 'drafts_snapshot',
      data: { overview: overview(), locks: [], comments: [] },
    })
    expect(s.summaries.length).toBe(1)
  })

  test('when and by whom, in words', () => {
    const now = Date.parse('2026-12-01T12:00:00Z')
    expect(ago('2026-12-01T11:59:50Z', now)).toBe('just now')
    expect(ago('2026-12-01T11:58:00Z', now)).toBe('2 min ago')
    expect(ago('2026-12-01T09:00:00Z', now)).toBe('3 h ago')
    expect(
      byWords(
        [
          { kind: 'agent', id: 'explorer' },
          { kind: 'user', id: 'sam' },
          { kind: 'agent', id: 'explorer' },
        ],
        'sam',
      ),
    ).toBe('the agent and you')
  })
})
