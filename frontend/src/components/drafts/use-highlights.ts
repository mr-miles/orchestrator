import { useEffect, useRef, useState } from 'react'
import { toast } from 'sonner'
import type { Highlights } from '@/lib/drafts'
import { useDrafts } from './context'

/** What someone else changed in ``doc`` since the person last looked (10 § Bookmarks, unread
 * and highlights). The first look starts the bookmark (nothing highlighted); leaving the
 * document, or Done, moves it to the version shown. */
export function useHighlights(doc: string, rev: number | undefined) {
  const { api } = useDrafts()
  const [hl, setHl] = useState<Highlights | null>(null)
  const shown = useRef(0)
  const loaded = useRef(false)
  useEffect(() => {
    if (rev !== undefined) shown.current = rev
  }, [rev])
  useEffect(() => {
    loaded.current = false
  }, [doc])
  useEffect(() => {
    if (rev === undefined) return
    let live = true
    const t = setTimeout(
      () => {
        api.highlights(doc).then(
          (h) => {
            if (!live) return
            loaded.current = true
            if (h.seen_rev === null) {
              void api.seen(doc, h.rev).catch(() => undefined)
              setHl({ ...h, seen_rev: h.rev })
            } else setHl(h)
          },
          () => undefined,
        )
      },
      loaded.current ? 400 : 0,
    )
    return () => {
      live = false
      clearTimeout(t)
    }
  }, [api, doc, rev])
  useEffect(
    () => () => {
      if (loaded.current) void api.seen(doc, shown.current).catch(() => undefined)
    },
    [api, doc],
  )
  const done = () => {
    const at = shown.current
    setHl((h) => h && { ...h, seen_rev: at, sections: [], removed: [] })
    api.seen(doc, at).catch((e: unknown) => toast.error(e instanceof Error ? e.message : String(e)))
  }
  return { hl: hl && hl.doc === doc ? hl : null, done }
}
