import { IllustrativeNotice } from '@/components/app/IllustrativeNotice'
import { ScanEye } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Spinner } from '@/components/ui/spinner'
import { RESTAURANT } from '@/config/restaurant'
import { DemoErrorBox } from '@/demo/DemoChrome'
import { DataGate } from '@/components/app/DataState'
import { Legend, StatusFloor } from '@/components/app/FloorPanel'
import { ReplayStrip } from '@/components/app/ReplayTransport'
import { SharedSessionBar } from '@/components/app/SharedSessionBar'
import { ScopeLine } from '@/components/app/ScopeLine'
import { TaskQueue } from '@/components/app/TaskQueue'
import { useCleaningDemo } from '@/demo/DemoProvider'
import { activeQueue } from '@/domain/projection'
import { useSession } from '@/state/session'
import { CleaningDemoView } from '@/views/staff/CleaningDemoView'
import { VisitorOnlyStaff } from '@/views/staff/VisitorOnlyStaff'

function Subtitle() {
  const { projection, run, sourceKind } = useSession()
  if (!projection) return null
  // Stage 8B.2: a recording without a table inventory is not "all clear"; it has no table monitoring.
  if (sourceKind === 'api' && run && run.tables.length === 0)
    return <p className="text-[15px] text-muted-foreground sm:text-base">Dining hall · no open cleaning requests.</p>
  const active = activeQueue(projection.incidents)
  const open = active.filter((i) => i.status === 'open').length
  const text =
    active.length === 0
      ? 'No tables need attention.'
      : open === 0
        ? `No new requests. ${active.length} ${active.length === 1 ? 'task is' : 'tasks are'} in progress or in review.`
        : `${open} ${open === 1 ? 'table needs' : 'tables need'} attention. Oldest request first.`
  return <p className="text-[15px] text-muted-foreground sm:text-base">{text}</p>
}

export function StaffView() {
  const { run, sourceKind, cameraVerification } = useSession()
  const demo = useCleaningDemo()
  if (demo.active) return <CleaningDemoView />
  const visitorOnly = sourceKind === 'api' && run !== null && run.tables.length === 0
  const starting = demo.phase === 'starting' || demo.phase === 'switching'
  return (
    <main className="mx-auto flex w-full max-w-[1720px] flex-col gap-4 px-4 py-4 sm:px-6 lg:px-8">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-[30px] leading-tight font-bold tracking-[-0.04em] text-balance sm:text-[34px]">Floor tasks</h1>
          {!visitorOnly && <Subtitle />}
        </div>
        {!visitorOnly && (
          <div className="flex flex-wrap items-center gap-3">
            <ScopeLine view="staff" />
            {/* Recorded table runs have no playback controls here: the simulated shift is the way in. */}
            {sourceKind === 'api' && RESTAURANT.features.shiftReplay && (
              <Button size="sm" variant="outline" onClick={demo.start} disabled={starting} data-testid="start-cleaning-demo">
                {starting && <Spinner data-icon="inline-start" />}
                {starting ? 'Starting…' : 'Start shift'}
              </Button>
            )}
          </div>
        )}
      </div>
      {!visitorOnly && sourceKind !== 'api' && <ReplayStrip />}
      {!visitorOnly && demo.error && <DemoErrorBox error={demo.error} onRetry={demo.start} />}
      <IllustrativeNotice runId={run?.runId} />
      <DataGate>
        {visitorOnly ? (
          <VisitorOnlyStaff />
        ) : (
        <>
        <SharedSessionBar />
        <div className="grid items-start gap-4 lg:grid-cols-[minmax(360px,440px)_minmax(0,1fr)] [&>*]:min-w-0">
          <section aria-label="Task queue" className="flex flex-col gap-3 rounded-2xl border bg-card p-4">
            <TaskQueue />
            <p className="flex items-center gap-2 px-1 pt-1 text-sm text-muted-foreground">
              <ScanEye aria-hidden="true" className="size-4 shrink-0" />
              {cameraVerification
                ? 'Camera confirmation closes the task. It does not confirm sanitation.'
                : '“Mark as cleaned” closes the task. It records staff confirmation, not sanitation.'}
            </p>
          </section>
          <section aria-labelledby="floor-title" className="flex flex-col gap-3 rounded-2xl border bg-card p-4 sm:p-5">
            <div className="flex items-baseline justify-between gap-3">
              <h2 id="floor-title" className="text-[21px] font-bold tracking-[-0.02em]">
                {run?.layout ? 'Dining room' : 'Tables'}
              </h2>
              <p className="tnum text-sm text-muted-foreground">
                {run?.tables.length ?? 0} tables{run?.layout ? ' · illustrative plan' : ' · schematic, not to scale'}
              </p>
            </div>
            <StatusFloor mapClassName="max-h-[min(560px,calc(100dvh-410px))] min-h-[300px]" />
            <Legend />
          </section>
        </div>
        </>
        )}
      </DataGate>
    </main>
  )
}
