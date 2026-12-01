import { Badge } from '@/components/ui/badge'
import { Skeleton } from '@/components/ui/skeleton'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { Progress } from '@/components/drafts/progress'
import { useFetch } from '@/hooks/use-fetch'
import { STAGE_LABEL } from '@/lib/drafts'
import { waitingText, type DraftRow } from '@/lib/drafts-view'
import { formatHash } from '@/lib/route'
import { useSettings } from '@/lib/settings'
import type { Attention, ChangeSummary } from '@/lib/types'

/** Workloads → Drafts (09): every change with an active draft, its stage, progress and what it
 * waits on. Refreshed whenever the attention items move (they include the drafting ones). */
export function DraftsPage({
  changes,
  defaultWorkspace,
  attention,
}: {
  changes: ChangeSummary[]
  defaultWorkspace: string
  attention: Attention | null
}) {
  const key = (attention?.needs_you ?? [])
    .filter((i) => i.kind === 'draft')
    .map((i) => i.key)
    .join()
  const { approver } = useSettings()
  const { data, error } = useFetch(
    () =>
      fetch(`/api/drafts?viewer=${encodeURIComponent(approver)}`).then(
        (r) => r.json() as Promise<{ drafts: DraftRow[] }>,
      ),
    `${key}:${changes.length}:${approver}`,
  )
  if (error) return <p className="text-sm text-destructive">{error}</p>
  if (!data) return <Skeleton className="h-48 w-full" />
  const rows = data.drafts.filter((d) => d.state !== 'accepted' || d.stage !== 'spec')
  if (!rows.length) return <p className="text-sm text-muted-foreground">No drafts at the moment.</p>
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>Change</TableHead>
          <TableHead>Stage</TableHead>
          <TableHead>Progress</TableHead>
          <TableHead>Waiting on</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {rows.map((d) => {
          const c = changes.find((x) => x.id === d.change)
          const w = waitingText(d)
          return (
            <TableRow key={d.change}>
              <TableCell>
                <a
                  className="hover:underline"
                  href={formatHash({
                    page: 'change',
                    ws: c?.workspace ?? defaultWorkspace,
                    cid: d.change,
                    tab: 'drafts',
                    focus: null,
                  })}
                >
                  {c?.goal || d.change}
                </a>
                {(d.unread ?? 0) > 0 && (
                  <Badge variant="secondary" className="ml-2">
                    new changes
                  </Badge>
                )}
              </TableCell>
              <TableCell>
                {STAGE_LABEL[d.stage]}
                {d.needs_review && (
                  <Badge variant="outline" className="ml-2">
                    Needs review
                  </Badge>
                )}
              </TableCell>
              <TableCell>
                <Progress value={d.progress} compact />
              </TableCell>
              <TableCell>
                <Badge variant={w.you ? 'destructive' : 'secondary'}>{w.text}</Badge>
                {d.open_feedback > 0 && (
                  <Badge variant="outline" className="ml-2">
                    sent back
                  </Badge>
                )}
              </TableCell>
            </TableRow>
          )
        })}
      </TableBody>
    </Table>
  )
}
