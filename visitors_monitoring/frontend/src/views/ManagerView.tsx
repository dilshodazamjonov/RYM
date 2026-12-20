import { lazy, Suspense } from 'react'
import { ListChecks } from 'lucide-react'
import { Skeleton } from '@/components/ui/skeleton'
import { Button } from '@/components/ui/button'
import { DataGate } from '@/components/app/DataState'
import { KpiStrip } from '@/components/app/Kpis'
import { ReplayStrip } from '@/components/app/ReplayTransport'
import { SeatingUse } from '@/components/app/SeatingUse'
import { useSession } from '@/state/session'
import { isVisitorEvent } from '@/domain/events'
import { ScopeLine } from '@/components/app/ScopeLine'
import { HallSummary } from '@/views/manager/HallSummary'
import { WorkflowPanel } from '@/components/app/WorkflowPanel'

// ECharts is only needed here; load it on demand to keep the first load small.
const ArrivalsPanel = lazy(() => import('@/components/app/ArrivalsChart').then((m) => ({ default: m.ArrivalsPanel })))
const DoorSummary = lazy(() => import('@/views/manager/DoorSummary'))

export function ManagerView() {
  const { run, sourceKind } = useSession()
  const kind = sourceKind !== 'api' ? 'local' : run?.tables.length ? 'tables' : 'door'
  // Stage 8B: a run whose table and visitor events share one verified recording shows both.
  const withVisitors = kind === 'tables' && (run?.timeline.events.some(isVisitorEvent) ?? false)
  return (
    <main className="mx-auto flex w-full max-w-[1720px] flex-col gap-4 px-4 py-4 sm:px-6 lg:px-8 lg:py-5">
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
      <ReplayStrip />
      <DataGate>
        {kind === 'tables' ? (
          <>
            <HallSummary />
            {withVisitors && (
              <section aria-label="Door and counter (same recording)" className="flex flex-col gap-4" data-testid="combined-door-summary">
                <h2 className="text-[21px] font-bold tracking-[-0.02em]">Door and counter · same recording</h2>
                <Suspense fallback={<Skeleton className="h-[420px] rounded-2xl" />}>
                  <DoorSummary />
                </Suspense>
              </section>
            )}
          </>
        ) : kind === 'door' ? (
          <Suspense fallback={<Skeleton className="h-[420px] rounded-2xl" />}>
            <DoorSummary />
          </Suspense>
        ) : (
          <>
            <KpiStrip />
            {run?.tables.length ? <WorkflowPanel /> : null}
            <div className="grid gap-4 lg:grid-cols-[6fr_5fr] [&>*]:min-w-0">
              <Suspense fallback={<Skeleton className="h-[420px] rounded-2xl" />}>
                <ArrivalsPanel />
              </Suspense>
              <SeatingUse />
            </div>
          </>
        )}
      </DataGate>
    </main>
  )
}
