import { lazy, Suspense } from 'react'
import { Skeleton } from '@/components/ui/skeleton'
import { DataGate } from '@/components/app/DataState'
import { IllustrativeNotice } from '@/components/app/IllustrativeNotice'
import { ReplayStrip } from '@/components/app/ReplayTransport'
import { ScopeLine } from '@/components/app/ScopeLine'
import { SeatingUse } from '@/components/app/SeatingUse'
import { isVisitorEvent } from '@/domain/events'
import { useSession } from '@/state/session'

const DoorSummary = lazy(() => import('@/views/manager/DoorSummary'))

/**
 * Manager · Floor analytics: the approved café heatmap (time spent, visits by area, camera view and
 * area ranking, unchanged) for café recordings, and seating use for table recordings.
 */
export function FloorAnalyticsView() {
  const { run, sourceKind } = useSession()
  const kind = sourceKind !== 'api' ? 'local' : run?.tables.length ? 'tables' : 'door'
  const withVisitors = kind === 'tables' && (run?.timeline.events.some(isVisitorEvent) ?? false)
  return (
    <main className="mx-auto flex w-full max-w-[1720px] flex-col gap-4 px-4 py-4 sm:px-6 lg:px-8 lg:py-5" data-testid="floor-analytics">
      <div>
        <h1 className="text-[30px] leading-tight font-bold tracking-[-0.04em] text-balance sm:text-[34px]">Floor analytics</h1>
        <ScopeLine view="manager" />
      </div>
      {/* Offline samples have no full-period summary: their figures follow the replay position. */}
      {kind === 'local' && <ReplayStrip />}
      <DataGate>
        {kind === 'door' ? (
          <Suspense fallback={<Skeleton className="h-[420px] rounded-2xl" />}>
            <DoorSummary />
          </Suspense>
        ) : (
          <>
            {kind === 'tables' && <IllustrativeNotice runId={run?.runId} />}
            <SeatingUse />
            {withVisitors && (
              <section aria-label="Door and counter (same recording)" className="flex flex-col gap-4" data-testid="combined-door-summary">
                <h2 className="text-[21px] font-bold tracking-[-0.02em]">Door and counter · same recording</h2>
                <Suspense fallback={<Skeleton className="h-[420px] rounded-2xl" />}>
                  <DoorSummary />
                </Suspense>
              </section>
            )}
          </>
        )}
      </DataGate>
    </main>
  )
}
