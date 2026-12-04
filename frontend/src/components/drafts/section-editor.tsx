import { useEffect, useRef, useState } from 'react'
import { ArrowDownIcon, ArrowUpIcon, PlusIcon, XIcon } from 'lucide-react'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Spinner } from '@/components/ui/spinner'
import { DraftApiError, type EditorInfo, type RefOption, type SectionView } from '@/lib/drafts'
import { useDrafts } from './context'
import { IdChip } from './rendered'
import { RichText, type Inline, type ProseDoc } from './rich-text'

export const RENEW_MS = 30_000

type ListValue = { items: { id: string | null; content: Inline }[] }
type RefValue = { items: { ref: string; note: string | null }[] }
type TableValue = { rows: Inline[][] }
type ChoiceValue = { value: string | null }

/** The editor for one section, generated from its rule (09 § Editors): it holds the section's
 * lock for this tab while open (renewed every 30 s), saves with the hash it opened with, and
 * never replaces what the person typed: a change underneath shows **View their version** /
 * **Keep mine**. */
export function SectionEditor({
  doc,
  section,
  onClose,
}: {
  doc: string
  section: SectionView
  onClose: () => void
}) {
  const { api, drafts } = useDrafts()
  const [info, setInfo] = useState<EditorInfo | null>(null)
  const [value, setValue] = useState<unknown>(null)
  const [base, setBase] = useState<string | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const [theirs, setTheirs] = useState(false)
  const [saving, setSaving] = useState(false)
  const held = useRef(false)

  // take the lock, then load the editor's value; renew while open; release on close
  useEffect(() => {
    let live = true
    api
      .lock(doc, section.key)
      .then(() => {
        held.current = true
        return api.editor(doc, section.key)
      })
      .then((i) => {
        if (!live) return
        setInfo(i)
        setValue(i.value)
        setBase(i.hash)
      })
      .catch((e: unknown) => {
        if (!live) return
        if (e instanceof DraftApiError && e.code === 'section_locked')
          setProblem(
            e.data.same_user
              ? "You're editing this in another tab."
              : 'Someone else is editing this section.',
          )
        else setProblem(e instanceof Error ? e.message : String(e))
      })
    const renew = setInterval(() => {
      if (held.current) api.lock(doc, section.key).catch(() => undefined)
    }, RENEW_MS)
    return () => {
      live = false
      clearInterval(renew)
      if (held.current) {
        held.current = false
        api.unlock(doc, section.key).catch(() => undefined)
      }
    }
  }, [api, doc, section.key])

  // the section changed underneath (the agent, before or while the editor was open)
  const current = drafts.docs[doc]?.sections.find((s) => s.key === section.key)
  const changedUnder = base !== null && current !== undefined && current.hash !== base

  const save = async (ifHash: string | null) => {
    setSaving(true)
    setProblem(null)
    try {
      await api.save(doc, section.key, value, ifHash)
      onClose()
    } catch (e) {
      if (e instanceof DraftApiError && e.code === 'conflict') setTheirs(true)
      else setProblem(e instanceof Error ? e.message : String(e))
    } finally {
      setSaving(false)
    }
  }
  const viewTheirs = async () => {
    const i = await api.editor(doc, section.key)
    setInfo(i)
    setValue(i.value)
    setBase(i.hash)
    setTheirs(false)
  }
  const keepMine = () => {
    setBase(current?.hash ?? base)
    setTheirs(false)
  }

  if (!info)
    return (
      <div className="rounded-md border p-3 text-sm text-muted-foreground">
        {problem ?? (
          <span className="flex items-center gap-2">
            <Spinner /> Opening the editor…
          </span>
        )}
        {problem && (
          <Button variant="ghost" size="sm" className="ml-2" onClick={onClose}>
            Close
          </Button>
        )}
      </div>
    )
  const r = info.rule
  return (
    <div
      className="space-y-3 rounded-md border border-primary/40 p-3"
      aria-label={`Editing ${r.heading}`}
    >
      <p className="text-xs text-muted-foreground" role="status">
        You're editing — {r.guidance}
      </p>
      {(changedUnder || theirs) && (
        <Alert>
          <AlertDescription className="flex flex-wrap items-center gap-2">
            The agent just changed this section.
            <Button size="sm" variant="outline" onClick={() => void viewTheirs()}>
              View their version
            </Button>
            <Button size="sm" variant="outline" onClick={keepMine}>
              Keep mine
            </Button>
          </AlertDescription>
        </Alert>
      )}
      {r.format === 'prose' && (
        <RichText
          label={r.heading}
          value={value as ProseDoc}
          onChange={(v) => setValue(v)}
          placeholder={r.guidance}
          autoFocus
        />
      )}
      {r.format === 'list' && !r.item_ref && (
        <ListEditor
          value={value as ListValue}
          onChange={setValue}
          label={r.heading}
          max={r.max_items}
        />
      )}
      {r.format === 'list' && r.item_ref && (
        <RefPicker doc={doc} section={section.key} value={value as RefValue} onChange={setValue} />
      )}
      {r.format === 'table' && (
        <TableEditor value={value as TableValue} onChange={setValue} columns={r.columns ?? []} />
      )}
      {r.format === 'choice' && (
        <select
          aria-label={r.heading}
          className="h-8 rounded-md border bg-background px-2 text-sm"
          value={(value as ChoiceValue).value ?? ''}
          onChange={(e) => setValue({ value: e.target.value || null })}
        >
          <option value="">Choose…</option>
          {r.enum?.map((v) => (
            <option key={v} value={v}>
              {v}
            </option>
          ))}
        </select>
      )}
      {problem && (
        <p className="text-sm text-destructive" role="alert">
          {problem}
        </p>
      )}
      <div className="flex gap-2">
        <Button
          size="sm"
          disabled={saving || changedUnder || theirs}
          onClick={() => void save(base || null)}
        >
          {saving ? 'Saving…' : 'Save'}
        </Button>
        <Button size="sm" variant="ghost" onClick={onClose}>
          Cancel
        </Button>
      </div>
    </div>
  )
}

function move<T>(xs: T[], i: number, d: number): T[] {
  const j = i + d
  if (j < 0 || j >= xs.length) return xs
  const out = [...xs]
  const a = out[i] as T
  out[i] = out[j] as T
  out[j] = a
  return out
}

/** One item per row: add, remove, reorder. Ids are read-only chips; new items get theirs on
 * save. No nesting. */
function ListEditor({
  value,
  onChange,
  label,
  max,
}: {
  value: ListValue
  onChange: (v: ListValue) => void
  label: string
  max?: number
}) {
  const [focus, setFocus] = useState<number | null>(null)
  const items = value.items
  const set = (xs: ListValue['items']) => onChange({ items: xs })
  const add = (at = items.length) => {
    set([...items.slice(0, at), { id: null, content: [] }, ...items.slice(at)])
    setFocus(at)
  }
  return (
    <div className="space-y-1.5">
      {/* keys: an item's id, else its position (new items are only appended or inserted) */}
      {items.map((it, i) => (
        <div key={it.id ?? `new-${i}-${items.length}`} className="flex items-start gap-1">
          <span className="w-14 shrink-0 pt-1">
            {it.id ? (
              <IdChip id={it.id} />
            ) : (
              <span className="text-xs text-muted-foreground">new</span>
            )}
          </span>
          <RichText
            single
            label={`${label} item ${i + 1}`}
            value={it.content}
            onChange={(c) =>
              set(items.map((x, j) => (j === i ? { ...x, content: c as Inline } : x)))
            }
            onEnter={() => add(i + 1)}
            autoFocus={focus === i}
          />
          <Button
            variant="ghost"
            size="icon-xs"
            aria-label="Move up"
            onClick={() => set(move(items, i, -1))}
          >
            <ArrowUpIcon />
          </Button>
          <Button
            variant="ghost"
            size="icon-xs"
            aria-label="Move down"
            onClick={() => set(move(items, i, 1))}
          >
            <ArrowDownIcon />
          </Button>
          <Button
            variant="ghost"
            size="icon-xs"
            aria-label={`Remove item ${i + 1}`}
            onClick={() => set(items.filter((_, j) => j !== i))}
          >
            <XIcon />
          </Button>
        </div>
      ))}
      <Button
        size="sm"
        variant="outline"
        onClick={() => add()}
        disabled={max !== undefined && items.length >= max}
      >
        <PlusIcon /> Add item
      </Button>
    </div>
  )
}

/** A picker of the referenced document's items: no typing of ids (QR2b). Each chosen item may
 * carry a short note. */
function RefPicker({
  doc,
  section,
  value,
  onChange,
}: {
  doc: string
  section: string
  value: RefValue
  onChange: (v: RefValue) => void
}) {
  const { api } = useDrafts()
  const [options, setOptions] = useState<RefOption[] | null>(null)
  useEffect(() => {
    api.refs(doc, section).then(
      (r) => setOptions(r.options),
      () => setOptions([]),
    )
  }, [api, doc, section])
  const chosen = new Set(value.items.map((x) => x.ref))
  const byId = Object.fromEntries((options ?? []).map((o) => [o.id, o]))
  const set = (items: RefValue['items']) => onChange({ items })
  return (
    <div className="space-y-2">
      {value.items.map((it, i) => (
        <div key={it.ref} className="flex flex-wrap items-center gap-2">
          <IdChip id={it.ref} text={byId[it.ref]?.text} />
          {options && !byId[it.ref] && (
            <span className="text-xs text-destructive">no longer exists</span>
          )}
          <Input
            aria-label={`Note for ${it.ref}`}
            className="h-7 max-w-xs flex-1"
            placeholder="Note (optional)"
            value={it.note ?? ''}
            onChange={(e) =>
              set(value.items.map((x, j) => (j === i ? { ...x, note: e.target.value || null } : x)))
            }
          />
          <Button
            variant="ghost"
            size="icon-xs"
            aria-label={`Remove ${it.ref}`}
            onClick={() => set(value.items.filter((_, j) => j !== i))}
          >
            <XIcon />
          </Button>
        </div>
      ))}
      {options === null ? (
        <Spinner />
      ) : (
        <select
          aria-label="Add an item"
          className="h-8 max-w-full rounded-md border bg-background px-2 text-sm"
          value=""
          onChange={(e) =>
            e.target.value && set([...value.items, { ref: e.target.value, note: null }])
          }
        >
          <option value="">Add…</option>
          {options
            .filter((o) => !chosen.has(o.id))
            .map((o) => (
              <option key={o.id} value={o.id}>
                {o.id} — {o.text}
              </option>
            ))}
        </select>
      )}
    </div>
  )
}

/** A grid with exactly the declared columns: rows are added and removed, cells are one line,
 * required cells are flagged until filled. */
function TableEditor({
  value,
  onChange,
  columns,
}: {
  value: TableValue
  onChange: (v: TableValue) => void
  columns: { name: string; required?: boolean }[]
}) {
  const rows = value.rows
  const set = (rs: Inline[][]) => onChange({ rows: rs })
  const empty = (c: Inline) => !c.some((n) => (n.text ?? '').trim())
  return (
    <div className="space-y-1.5">
      <table className="w-full text-sm">
        <thead>
          <tr>
            {columns.map((c) => (
              <th key={c.name} className="px-1 text-left font-medium">
                {c.name}
                {c.required && <span className="text-muted-foreground"> (needed)</span>}
              </th>
            ))}
            <th />
          </tr>
        </thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={`${i}-${rows.length}`}>
              {columns.map((c, j) => (
                <td key={c.name} className="p-1 align-top">
                  <RichText
                    single
                    label={`${c.name}, row ${i + 1}`}
                    value={row[j] ?? []}
                    onChange={(v) =>
                      set(
                        rows.map((r, k) =>
                          k === i ? r.map((x, m) => (m === j ? (v as Inline) : x)) : r,
                        ),
                      )
                    }
                    className={
                      c.required && empty(row[j] ?? [])
                        ? '[&_[role=textbox]]:border-destructive'
                        : ''
                    }
                  />
                </td>
              ))}
              <td className="p-1 align-top">
                <Button
                  variant="ghost"
                  size="icon-xs"
                  aria-label={`Remove row ${i + 1}`}
                  onClick={() => set(rows.filter((_, k) => k !== i))}
                >
                  <XIcon />
                </Button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <Button size="sm" variant="outline" onClick={() => set([...rows, columns.map(() => [])])}>
        <PlusIcon /> Add row
      </Button>
    </div>
  )
}
