import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { reconcile } from '@/data/api/reconcile'
import { clockLabel } from '@/domain/format'
import { useSession } from '@/state/session'
import { Badge } from '@/components/ui/badge'
import { PROVENANCE_LABEL, provenanceOf, sourceLabel } from './scope'

/**
 * One short line for every view: data source and time scope, e.g. "Café · Recorded · 5 min ·
 * Full period" or "Café · Recorded · 5 min · Activity through 04:35". Degraded states stay
 * visible here; ids, cameras and checks live in Details.
 */
export function ScopeLine({ view, className }: { view: 'manager' | 'replay' | 'staff'; className?: string }) {
  const { sourceKind, run, summary, setSummary, managerAtMs, clock, analytics, projection } = useSession()
  if (!run) return null
  const isApi = sourceKind === 'api'
  const provenance = provenanceOf(sourceKind, run)
  const manager = view === 'manager'
  const inSummary = manager && summary
  const atMs = manager ? managerAtMs : clock.atMs
  const scope = inSummary ? 'Full period' : `Activity through ${clockLabel(atMs)}`
  const problem = !isApi
    ? null
    : analytics.status === 'error'
      ? 'live figures unavailable'
      : reconcile(projection, analytics.snapshot).status === 'mismatch'
        ? 'replay and API differ'
        : null
  return (
    <div
      className={cn('flex flex-wrap items-center gap-x-3 gap-y-1', className)}
      data-testid={manager ? 'manager-scope' : `${view}-scope`}
      data-mode={inSummary ? 'summary' : 'replay'}
    >
      <Badge
        variant={provenance === 'recorded' ? 'live' : provenance === 'scripted' ? 'contract' : 'sample'}
        data-testid="provenance-badge"
        data-provenance={provenance}
      >
        {PROVENANCE_LABEL[provenance]}
      </Badge>
      <p className="tnum text-[15px] text-muted-foreground sm:text-base">
        <span data-testid="scope-text">
          {sourceLabel(sourceKind, run)} · {scope}
        </span>
        {problem && <span className="font-semibold text-destructive"> · {problem}</span>}
      </p>
      {manager && isApi && (
        inSummary ? (
          <Button size="sm" variant="outline" onClick={() => setSummary(false)}>
            Follow replay at {clockLabel(clock.atMs)}
          </Button>
        ) : (
          !clock.playing && (
            <Button size="sm" variant="outline" onClick={() => setSummary(true)}>
              Show full period
            </Button>
          )
        )
      )}
    </div>
  )
}
