import { createContext, useContext } from 'react'
import type { DraftsApi, DraftsState, StageName } from '@/lib/drafts'

/** Where the drafts view is: the open document and the section or item to show. */
export interface Place {
  doc: string
  /** a section key, or an item id (``O-2``) to highlight */
  target?: string
}

export interface DraftsCtx {
  cid: string
  api: DraftsApi
  drafts: DraftsState
  /** the person's name (``approver``) */
  me: string
  stage: StageName
  /** open a document (and scroll to a section or item); pushes onto the back stack */
  open: (p: Place) => void
  /** show a question in the Interview */
  showQuestion: (qid: string) => void
  /** join a fetched document to the state */
  patch: (f: (d: DraftsState) => DraftsState) => void
  /** the user touched the document panel (Follow agent holds off for a while) */
  touched: () => void
}

export const DraftsContext = createContext<DraftsCtx | null>(null)

export function useDrafts(): DraftsCtx {
  const c = useContext(DraftsContext)
  if (!c) throw new Error('useDrafts outside the drafts view')
  return c
}
