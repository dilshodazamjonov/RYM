import { lazy, Suspense } from 'react'
import { ListChecks } from 'lucide-react'
import { Skeleton } from '@/components/ui/skeleton'
import { Button } from '@/components/ui/button'
import { DataGate } from '@/components/app/DataState'
import { KpiStrip } from '@/components/app/Kpis'
import { ReplayStrip } from '@/components/app/ReplayTransport'
import { SeatingUse } from '@/components/app/SeatingUse'
import { useSession } from '@/state/session'
import { catalogEntry } from '@/data/api/catalog'
import { clockLabel } from '@/domain/format'
import { HallSummary } from '@/views/manager/HallSummary'

// ECharts is only needed here; load it on demand to keep the first load small.
const ArrivalsPanel = lazy(() => import('@/components/app/ArrivalsChart').then((m) => ({ default: m.ArrivalsPanel })))
const DoorSummary = lazy(() => import('@/views/manager/DoorSummary'))

/** Which instant the figures describe, and a way to switch between summary and replay. */
function ScopeLine() {
  const { sourceKind, summary, setSummary, run, managerAtMs, clock } = useSession()
  if (sourceKind !== 'api' || !run) return null
  return (
    <div className="flex flex-wrap items-center gap-3 rounded-xl border bg-card px-4 py-2.5 text-sm" data-testid="manager-scope" data-mode={summary ? 'summary' : 'replay'}>
      {summary ? (
        <>
          <span className="font-semibold">
            Full-recording summary · {clockLabel(0)}–{clockLabel(managerAtMs)}
          </span>
          <span className="text-muted-foreground">{run.timelineLabel ? `(${run.timelineLabel.toLowerCase()})` : ''}</span>
          <Button size="sm" variant="outline" className="ml-auto" onClick={() => setSummary(false)}>
            Follow replay at {clockLabel(clock.atMs)}
          </Button>
        </>
      ) : (
        <>
          <span className="font-semibold">Following the replay · data up to {clockLabel(managerAtMs)}</span>
          {!clock.playing && (
            <Button size="sm" variant="outline" className="ml-auto" onClick={() => setSummary(true)}>
              Show full recording
            </Button>
          )}
        </>
      )}
    </div>
  )
}

export function ManagerView() {
  const { run, sourceKind } = useSession()
  const kind = sourceKind !== 'api' ? 'local' : run?.tables.length ? 'tables' : 'door'
  const entry = catalogEntry(run?.runId)
  const subtitle = run?.illustrativeShift
    ? `${run.siteLabel} · ${run.illustrativeShift.serviceLabel}`
    : entry
      ? entry.label
      : run
        ? `${run.title} · camera ${run.cameraId}`
        : ''
  return (
    <main className="mx-auto flex w-full max-w-[1720px] flex-col gap-4 px-4 py-4 sm:px-6 lg:px-8 lg:py-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-[30px] leading-tight font-bold tracking-[-0.04em] text-balance sm:text-[34px]">{kind === 'door' ? 'Café door' : 'Shift overview'}</h1>
          <p className="text-[15px] text-muted-foreground sm:text-base">{subtitle}</p>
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
        <ScopeLine />
        {kind === 'tables' ? (
          <HallSummary />
        ) : kind === 'door' ? (
          <Suspense fallback={<Skeleton className="h-[420px] rounded-2xl" />}>
            <DoorSummary />
          </Suspense>
        ) : (
          <>
            <KpiStrip />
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
