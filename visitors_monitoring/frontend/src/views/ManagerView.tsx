import { lazy, Suspense } from 'react'
import { ListChecks } from 'lucide-react'
import { Skeleton } from '@/components/ui/skeleton'
import { Button } from '@/components/ui/button'
import { DataGate } from '@/components/app/DataState'
import { KpiStrip } from '@/components/app/Kpis'
import { ReplayStrip } from '@/components/app/ReplayTransport'
import { useSession } from '@/state/session'
import { ScopeLine } from '@/components/app/ScopeLine'
import { WorkflowPanel } from '@/components/app/WorkflowPanel'
import { BusinessOverview } from '@/views/manager/BusinessOverview'

// ECharts is only needed here; load it on demand to keep the first load small.
const ArrivalsPanel = lazy(() => import('@/components/app/ArrivalsChart').then((m) => ({ default: m.ArrivalsPanel })))

/**
 * Manager · Overview. API runs: the business dashboard for the whole recording (playback stays in
 * Replay). Offline samples keep their replay-driven figures and transport (no full-period summary).
 */
export function ManagerView() {
  const { run, sourceKind } = useSession()
  const kind = sourceKind !== 'api' ? 'local' : run?.tables.length ? 'tables' : 'door'
  return (
    <main className="mx-auto flex w-full max-w-[1720px] flex-col gap-4 px-4 py-4 sm:px-6 lg:px-8 lg:py-5" data-testid="manager-overview">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-[30px] leading-tight font-bold tracking-[-0.04em] text-balance sm:text-[34px]">{kind === 'door' ? 'Café' : 'Shift overview'}</h1>
          <ScopeLine view="manager" />
        </div>
        <Button variant="outline" size="lg" asChild>
          <a href="#/staff">
            <ListChecks data-icon="inline-start" />
            View floor tasks
          </a>
        </Button>
      </div>
      {kind === 'local' && <ReplayStrip />}
      <DataGate>
        {kind === 'local' ? (
          <>
            <KpiStrip />
            {run?.tables.length ? <WorkflowPanel /> : null}
            <Suspense fallback={<Skeleton className="h-[420px] rounded-2xl" />}>
              <ArrivalsPanel />
            </Suspense>
          </>
        ) : (
          <BusinessOverview />
        )}
      </DataGate>
    </main>
  )
}
