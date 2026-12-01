import { useEffect, useRef, useState } from 'react'
import { CheckIcon } from 'lucide-react'
import { toast } from 'sonner'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'
import {
  DraftApiError,
  isPlayback,
  openQuestions,
  settledQuestions,
  STAGE_LABEL,
  type AnswerValue,
  type Feedback,
  type Question,
  type StageName,
} from '@/lib/drafts'
import { useDrafts } from './context'
import { answerText, typeLabel } from '@/lib/drafts-view'

const SOURCE: Record<string, string> = {
  intake: 'The requirements agent',
  planner: 'The planning agent',
  critic: 'The design reviewer',
  signoff: 'The sign-off',
}

/** The Interview (08, 09): feedback on top, the open questions (the play-back last), Agree with
 * all remaining, That's all for now, and what's settled. */
export function InterviewPanel({ stage, focusQid }: { stage: StageName; focusQid: string | null }) {
  const { api, drafts } = useDrafts()
  const open = openQuestions(drafts, stage)
  const playbacks = open.filter(isPlayback)
  const ordinary = open.filter((q) => !isPlayback(q))
  const settled = settledQuestions(drafts, stage)
  const staleCheck = Object.values(drafts.questions).some(
    (q) =>
      q.stage === stage && isPlayback(q) && q.status === 'withdrawn' && !playbacks.length && q.note,
  )
  const feedback = Object.values(drafts.feedback).filter(
    (f) => f.stage === stage && f.points.some((p) => !p.addressed),
  )
  const agreeable = ordinary.filter((q) => q.recommendation)
  const [confirmAll, setConfirmAll] = useState(false)
  const answered = settled.filter((q) => {
    const turn = drafts.turns[stage]
    return q.answer && (!turn || Date.parse(q.answer.at) > Date.parse(turn.at))
  }).length

  // leaving the Interview (or the page) tells the agent at once if answers are waiting
  useEffect(() => {
    const bye = () =>
      void fetch(`${api.base}/interview/leave`, {
        method: 'POST',
        keepalive: true,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(api.me),
      }).catch(() => undefined)
    window.addEventListener('pagehide', bye)
    return () => {
      window.removeEventListener('pagehide', bye)
      api.leave().catch(() => undefined)
    }
  }, [api])

  const agreeAll = async () => {
    try {
      await api.agreeAll(agreeable)
      toast.success(`Agreed with ${agreeable.length} suggestion${agreeable.length > 1 ? 's' : ''}`)
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e))
    } finally {
      setConfirmAll(false)
    }
  }
  return (
    <div className="space-y-4">
      {feedback.map((f) => (
        <FeedbackCard key={f.path} feedback={f} />
      ))}
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="font-semibold">Open now ({open.length})</h3>
        {agreeable.length > 1 && (
          <Button size="sm" variant="outline" onClick={() => setConfirmAll(true)}>
            Agree with all remaining
          </Button>
        )}
      </div>
      {confirmAll && (
        <div
          className="space-y-2 rounded-md border p-3 text-sm"
          role="dialog"
          aria-label="Agree with all remaining"
        >
          <p>You'll agree with the agent's suggestion for:</p>
          <ul className="ml-4 list-disc">
            {agreeable.map((q) => (
              <li key={q.id}>
                {q.title}: <strong>{answerText(q, q.recommendation?.answer)}</strong>
              </li>
            ))}
          </ul>
          <div className="flex gap-2">
            <Button size="sm" onClick={() => void agreeAll()}>
              Agree with these
            </Button>
            <Button size="sm" variant="ghost" onClick={() => setConfirmAll(false)}>
              Cancel
            </Button>
          </div>
        </div>
      )}
      {open.length === 0 && !staleCheck && (
        <p className="text-sm text-muted-foreground">Nothing waiting for you here.</p>
      )}
      {[...ordinary, ...playbacks].map((q) => (
        <QuestionCard key={q.id} q={q} focused={focusQid === q.id} />
      ))}
      {staleCheck && (
        <p className="rounded-md border border-dashed p-3 text-sm text-muted-foreground">
          The documents changed: the agent will check them with you again.
        </p>
      )}
      {answered > 0 && (
        <div
          className="flex flex-wrap items-center gap-2 rounded-md bg-muted p-2 text-sm"
          role="status"
        >
          The agent will pick up your {answered === 1 ? 'answer' : `${answered} answers`} in a
          moment.
          <Button
            size="sm"
            variant="outline"
            onClick={() => void api.doneForNow().catch(() => undefined)}
          >
            That's all for now
          </Button>
        </div>
      )}
      {settled.length > 0 && (
        <details className="space-y-2">
          <summary className="cursor-pointer font-semibold">Settled ({settled.length})</summary>
          {settled.map((q) => (
            <QuestionCard key={q.id} q={q} focused={focusQid === q.id} />
          ))}
        </details>
      )}
    </div>
  )
}

function FeedbackCard({ feedback }: { feedback: Feedback }) {
  return (
    <div className="space-y-2 rounded-md border border-amber-500/50 bg-amber-500/5 p-3 text-sm">
      <p className="font-medium">
        {SOURCE[feedback.source] ?? 'Someone'} sent this back to the{' '}
        {STAGE_LABEL[feedback.stage].toLowerCase()}:
      </p>
      <ul className="space-y-1">
        {feedback.points.map((p) => (
          <li key={p.id} className="flex gap-2">
            {p.addressed ? (
              <CheckIcon
                className="mt-0.5 size-4 shrink-0 text-green-600"
                aria-label="Dealt with"
              />
            ) : (
              <span
                className="mt-1.5 size-2 shrink-0 rounded-full bg-amber-500"
                aria-label="To deal with"
              />
            )}
            <span>
              {p.text}
              {p.note && <span className="block text-muted-foreground">{p.note}</span>}
            </span>
          </li>
        ))}
      </ul>
    </div>
  )
}

/** One question: its options by kind, the agent's suggestion (if it has grounds for one), and
 * the person's choices. Number keys pick options when the card has focus; Enter answers. */
function QuestionCard({ q, focused }: { q: Question; focused: boolean }) {
  const { api, open } = useDrafts()
  const card = useRef<HTMLDivElement>(null)
  const [changing, setChanging] = useState(false)
  const [a, setA] = useState<AnswerValue>({})
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  useEffect(() => {
    if (focused) {
      card.current?.scrollIntoView?.({ block: 'center', behavior: 'smooth' })
      card.current?.focus()
    }
  }, [focused])
  const settled = q.status !== 'open'
  const play = isPlayback(q)
  const act = async (fn: () => Promise<unknown>) => {
    setBusy(true)
    setProblem(null)
    try {
      await fn()
      setChanging(false)
      setA({})
      setNote('')
    } catch (e) {
      setProblem(
        e instanceof DraftApiError && e.code === 'conflict'
          ? 'The agent just changed this question — have another look.'
          : e instanceof Error
            ? e.message
            : String(e),
      )
    } finally {
      setBusy(false)
    }
  }
  const withNote = (v: AnswerValue): AnswerValue => (note.trim() ? { ...v, note: note.trim() } : v)
  const ready =
    q.kind === 'free_text'
      ? !!a.text?.trim()
      : q.kind === 'multi_choice'
        ? !!a.values?.length
        : q.kind === 'form'
          ? (q.fields ?? []).every((f) => !f.required || a.fields?.[f.key]?.trim())
          : !!a.value && (a.value !== 'other' || !!a.other_text?.trim())
  const submit = () => ready && void act(() => api.answer(q, withNote(a)))
  const onKey = (e: React.KeyboardEvent) => {
    if (settled && !changing) return
    const n = Number(e.key)
    if (
      (q.kind === 'single_choice' || q.kind === 'confirm') &&
      n >= 1 &&
      e.target === card.current
    ) {
      const opts = q.kind === 'confirm' ? ['yes', 'no'] : (q.options ?? []).map((o) => o.value)
      if (opts[n - 1]) setA({ value: opts[n - 1] })
    }
    if (e.key === 'Enter' && e.target === card.current) submit()
  }
  const unlinked = !(q.sections ?? []).length
  return (
    <div
      ref={card}
      tabIndex={-1}
      onKeyDown={onKey}
      data-question={q.id}
      aria-label={q.title}
      className={`space-y-2 rounded-md border p-3 text-sm outline-none ${focused ? 'ring-2 ring-primary/50' : ''}`}
    >
      <div className="flex items-start gap-2">
        <p className="font-medium">{q.title}</p>
        {q.not_sure && <Badge variant="outline">Not sure yet</Badge>}
        {q.status === 'out_of_scope' && <Badge variant="outline">Out of scope</Badge>}
      </div>
      <p className="whitespace-pre-wrap text-muted-foreground">{q.body}</p>
      {(q.sections ?? []).length > 0 && (
        <p className="flex flex-wrap gap-1 text-xs text-muted-foreground">
          About:
          {(q.sections ?? []).map((s) => (
            <button
              key={`${s.doc}/${s.section}`}
              type="button"
              className="underline"
              onClick={() => open({ doc: s.doc, target: s.section })}
            >
              {typeLabel(s.doc)} › {s.section}
            </button>
          ))}
        </p>
      )}
      {settled && !changing ? (
        <div className="flex flex-wrap items-center gap-2">
          {q.answer && (
            <p>
              <span className="text-muted-foreground">Your answer:</span>{' '}
              <strong>{answerText(q, q.answer.value)}</strong>
              {q.answer.agreed_with_recommendation && (
                <span className="text-muted-foreground"> (you agreed with the suggestion)</span>
              )}
            </p>
          )}
          {q.status === 'settled' && !play && (
            <Button size="xs" variant="ghost" onClick={() => setChanging(true)}>
              Change answer
            </Button>
          )}
        </div>
      ) : (
        <>
          {q.recommendation && !play && (
            <div className="rounded-md bg-muted p-2">
              <p>
                Suggested: <strong>{answerText(q, q.recommendation.answer)}</strong>
              </p>
              <p className="text-xs text-muted-foreground">{q.recommendation.why}</p>
            </div>
          )}
          <AnswerInput q={q} a={a} setA={setA} />
          <Input
            aria-label="Add a note (optional)"
            placeholder="Add a note (optional)"
            className="h-7"
            value={note}
            onChange={(e) => setNote(e.target.value)}
          />
          {problem && (
            <p className="text-destructive" role="alert">
              {problem}
            </p>
          )}
          <div className="flex flex-wrap gap-2">
            <Button size="sm" disabled={busy || !ready} onClick={submit}>
              Answer
            </Button>
            {q.recommendation && !play && (
              <Button
                size="sm"
                variant="outline"
                disabled={busy}
                onClick={() => void act(() => api.agree(q, note.trim() || undefined))}
              >
                <CheckIcon /> Agree
              </Button>
            )}
            {!play && (
              <Button
                size="sm"
                variant="ghost"
                disabled={busy}
                onClick={() => void act(() => api.notSure(q, note.trim() || undefined))}
              >
                Not sure
              </Button>
            )}
            {unlinked && !play && (
              <Button
                size="sm"
                variant="ghost"
                disabled={busy}
                onClick={() => void act(() => api.outOfScope(q, note.trim() || undefined))}
              >
                Out of scope
              </Button>
            )}
            {changing && (
              <Button size="sm" variant="ghost" onClick={() => setChanging(false)}>
                Cancel
              </Button>
            )}
          </div>
        </>
      )}
    </div>
  )
}

function AnswerInput({
  q,
  a,
  setA,
}: {
  q: Question
  a: AnswerValue
  setA: (a: AnswerValue) => void
}) {
  const name = `answer-${q.id}`
  if (q.kind === 'confirm')
    return (
      <div className="flex gap-2" role="radiogroup" aria-label={q.title}>
        {[
          ['yes', 'Yes'],
          ['no', 'No'],
        ].map(([v, l]) => (
          <Button
            key={v}
            size="sm"
            role="radio"
            aria-checked={a.value === v}
            variant={a.value === v ? 'default' : 'outline'}
            onClick={() => setA({ value: v })}
          >
            {l}
          </Button>
        ))}
      </div>
    )
  if (q.kind === 'free_text')
    return (
      <Textarea
        aria-label="Your answer"
        placeholder="In your own words"
        value={a.text ?? ''}
        onChange={(e) => setA({ text: e.target.value })}
      />
    )
  if (q.kind === 'form')
    return (
      <div className="space-y-2">
        {(q.fields ?? []).map((f) => (
          <label key={f.key} className="block space-y-1">
            <span className="text-xs font-medium">
              {f.label}
              {f.required && ' (needed)'}
            </span>
            {f.kind === 'choice' ? (
              <select
                className="h-8 w-full rounded-md border bg-background px-2"
                value={a.fields?.[f.key] ?? ''}
                onChange={(e) => setA({ fields: { ...a.fields, [f.key]: e.target.value } })}
              >
                <option value="">Choose…</option>
                {(f.options ?? []).map((o) => (
                  <option key={o.value} value={o.value}>
                    {o.label}
                  </option>
                ))}
              </select>
            ) : f.kind === 'long_text' ? (
              <Textarea
                value={a.fields?.[f.key] ?? ''}
                onChange={(e) => setA({ fields: { ...a.fields, [f.key]: e.target.value } })}
              />
            ) : (
              <Input
                type={f.kind === 'number' ? 'number' : 'text'}
                value={a.fields?.[f.key] ?? ''}
                onChange={(e) => setA({ fields: { ...a.fields, [f.key]: e.target.value } })}
              />
            )}
          </label>
        ))}
      </div>
    )
  const multi = q.kind === 'multi_choice'
  const opts = [
    ...(q.options ?? []),
    ...(q.allow_other ? [{ value: 'other', label: 'Something else…' }] : []),
  ]
  const picked = (v: string) => (multi ? (a.values ?? []).includes(v) : a.value === v)
  const toggle = (v: string) =>
    multi
      ? setA({
          ...a,
          values: picked(v) ? (a.values ?? []).filter((x) => x !== v) : [...(a.values ?? []), v],
        })
      : setA({ value: v, ...(v === 'other' ? { other_text: a.other_text } : {}) })
  const otherOn = picked('other')
  return (
    <fieldset className="space-y-1">
      <legend className="sr-only">{q.title}</legend>
      {opts.map((o, i) => (
        <label
          key={o.value}
          className="flex cursor-pointer items-start gap-2 rounded-md p-1 hover:bg-muted"
        >
          <input
            type={multi ? 'checkbox' : 'radio'}
            name={name}
            checked={picked(o.value)}
            onChange={() => toggle(o.value)}
            className="mt-1"
          />
          <span>
            <span className="mr-1 text-xs text-muted-foreground">{i + 1}.</span>
            {o.label}
            {'description' in o && o.description && (
              <span className="block text-xs text-muted-foreground">{o.description}</span>
            )}
          </span>
        </label>
      ))}
      {otherOn && (
        <Input
          aria-label="Something else"
          placeholder="Say what"
          value={a.other_text ?? ''}
          onChange={(e) => setA({ ...a, other_text: e.target.value })}
        />
      )}
    </fieldset>
  )
}
