import { Children, isValidElement, useMemo, type ReactNode } from 'react'
import Markdown, { type Components } from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { cn } from 'cn'
import type { Backlink } from '@/lib/drafts'
import { ID_RE, refItems } from '@/lib/drafts-view'
import { useDrafts, type Place } from './context'

const WIKI = /\[\[([^\]\n]+)\]\]/g

/** An item id as a chip: what documents point at each other with. A click goes to the item. */
export function IdChip({
  id,
  doc,
  text,
  highlighted,
}: {
  id: string
  doc?: string
  text?: string
  highlighted?: boolean
}) {
  const { open } = useDrafts()
  const label = text ? `${id} — ${text}` : id
  return (
    <button
      type="button"
      data-id-chip={id}
      onClick={doc ? () => open({ doc, target: id }) : undefined}
      disabled={!doc}
      title={doc ? `Go to ${label}` : label}
      className={cn(
        'mr-1 inline-flex max-w-full items-center gap-1 rounded-md border px-1.5 py-px align-baseline font-mono text-xs',
        doc ? 'cursor-pointer hover:bg-muted' : 'cursor-default',
        highlighted && 'border-primary bg-primary/10',
      )}
    >
      {id}
      {text && <span className="truncate font-sans text-muted-foreground">{text}</span>}
    </button>
  )
}

const plainText = (n: ReactNode): string =>
  Children.toArray(n)
    .map((c) =>
      typeof c === 'string' || typeof c === 'number'
        ? String(c)
        : isValidElement<{ children?: ReactNode }>(c)
          ? plainText(c.props.children)
          : '',
    )
    .join('')

/** "Used by REQ-1, REQ-3": what cites an item, each one click away. */
export function UsedBy({ links, title = 'Used by' }: { links?: Backlink[]; title?: string }) {
  const { open } = useDrafts()
  if (!links?.length) return null
  return (
    <span className="ml-1 text-xs text-muted-foreground">
      · {title}{' '}
      {links.map((b, i) => (
        <span key={`${b.doc}-${b.section}-${i}`}>
          {i > 0 && ', '}
          <button
            type="button"
            className="text-primary hover:underline"
            onClick={() => open({ doc: b.doc, target: b.target ?? undefined })}
          >
            {b.label}
          </button>
        </span>
      ))}
    </span>
  )
}

const LEAD_ID = /^([A-Z][A-Z0-9]*-[1-9][0-9]*)\b/

/** Read-only markdown: GFM, no raw HTML, item ids (``**O-2**``) as chips with what cites them,
 * ``[[doc]]`` links as document chips. Links to the web open in a new tab. */
export function Rendered({
  content,
  highlight,
  className,
  backlinks,
}: {
  content: string
  highlight?: string
  className?: string
  backlinks?: Record<string, Backlink[]>
}) {
  const { open } = useDrafts()
  // stable across renders: the stream re-renders often, and new component types would remount
  // the content (losing a text selection being made to comment on)
  const components = useMemo(
    () => markdownComponents(open, highlight, backlinks),
    [open, highlight, backlinks],
  )
  const text = content.replace(WIKI, (_, d: string) => `[${d}](#draft:${encodeURIComponent(d)})`)
  return (
    <div className={cn('space-y-2 leading-relaxed', className)}>
      <Markdown remarkPlugins={[remarkGfm]} components={components} skipHtml>
        {text}
      </Markdown>
    </div>
  )
}

function markdownComponents(
  open: (p: Place) => void,
  highlight: string | undefined,
  backlinks: Record<string, Backlink[]> | undefined,
): Components {
  return {
    li: ({ children }) => {
      const id = LEAD_ID.exec(plainText(children).trim())?.[1]
      return (
        <li>
          {children}
          {id && <UsedBy links={backlinks?.[id]} />}
        </li>
      )
    },
    strong: ({ children }) => {
      const t = plainText(children)
      return ID_RE.test(t) ? (
        <span data-item={t} id={`item-${t}`}>
          <IdChip id={t} highlighted={highlight === t} />
        </span>
      ) : (
        <strong>{children}</strong>
      )
    },
    a: ({ href, children }) =>
      href?.startsWith('#draft:') ? (
        <button
          type="button"
          className="rounded border px-1 text-sm hover:bg-muted"
          onClick={() => open({ doc: decodeURIComponent(href.slice(7)) })}
        >
          {children}
        </button>
      ) : (
        <a href={href} target="_blank" rel="noreferrer noopener" className="underline">
          {children}
        </a>
      ),
    h1: ({ children }) => <p className="font-semibold">{children}</p>,
    h2: ({ children }) => <p className="font-semibold">{children}</p>,
    h3: ({ children }) => <p className="font-semibold">{children}</p>,
    img: ({ alt }) => <span>{alt}</span>,
    ul: ({ children }) => <ul className="ml-5 list-disc space-y-1">{children}</ul>,
    ol: ({ children }) => <ol className="ml-5 list-decimal space-y-1">{children}</ol>,
    table: ({ children }) => (
      <div className="overflow-x-auto">
        <table className="w-full border-collapse text-sm [&_td]:border [&_td]:px-2 [&_td]:py-1 [&_th]:border [&_th]:px-2 [&_th]:py-1 [&_th]:text-left">
          {children}
        </table>
      </div>
    ),
    pre: ({ children }) => (
      <pre className="overflow-x-auto rounded-md bg-muted p-3 text-xs">{children}</pre>
    ),
    code: ({ children }) => <code className="rounded bg-muted px-1 text-[0.9em]">{children}</code>,
  }
}

/** A reference list as chips: each referenced item with its text (from the picker options) and
 * a click through to it; a reference to an item that no longer exists is marked. */
export function RefList({
  content,
  options,
}: {
  content: string
  options: Record<string, { text: string; doc: string }> | null
}) {
  const items = refItems(content)
  return (
    <ul className="space-y-1">
      {items.map((it) => {
        const o = options?.[it.ref]
        return (
          <li key={it.ref} className="flex flex-wrap items-baseline gap-1">
            <IdChip id={it.ref} doc={o?.doc} text={o?.text} />
            {options && !o && (
              <span className="text-xs text-destructive">
                no longer exists — needs a new choice
              </span>
            )}
            {it.note && <span className="text-sm text-muted-foreground">{it.note}</span>}
          </li>
        )
      })}
    </ul>
  )
}
