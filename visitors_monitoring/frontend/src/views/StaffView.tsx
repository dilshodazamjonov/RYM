import { ScanEye } from 'lucide-react'
import { DataGate } from '@/components/app/DataState'
import { Legend, StatusFloor } from '@/components/app/FloorPanel'
import { ReplayStrip } from '@/components/app/ReplayTransport'
import { SharedSessionBar } from '@/components/app/SharedSessionBar'
import { TaskQueue } from '@/components/app/TaskQueue'
import { activeQueue } from '@/domain/projection'
import { useSession } from '@/state/session'

function Subtitle() {
  const { projection } = useSession()
  if (!projection) return null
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
  const { run } = useSession()
  return (
    <main className="mx-auto flex w-full max-w-[1720px] flex-col gap-4 px-4 py-4 sm:px-6 lg:px-8">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-[30px] leading-tight font-bold tracking-[-0.04em] text-balance sm:text-[34px]">Floor tasks</h1>
          <Subtitle />
        </div>
        <p className="text-sm text-muted-foreground">{run ? `${run.siteLabel} · ${run.provenance.badge}` : ''}</p>
      </div>
      <ReplayStrip />
      <DataGate>
        <SharedSessionBar />
        <div className="grid items-start gap-4 lg:grid-cols-[minmax(360px,440px)_minmax(0,1fr)] [&>*]:min-w-0">
          <section aria-label="Task queue" className="flex flex-col gap-3 rounded-2xl border bg-card p-4">
            <TaskQueue />
            <p className="flex items-center gap-2 px-1 pt-1 text-sm text-muted-foreground">
              <ScanEye aria-hidden="true" className="size-4 shrink-0" />
              Camera confirmation closes the task. It does not confirm sanitation.
            </p>
          </section>
          <section aria-labelledby="floor-title" className="flex flex-col gap-3 rounded-2xl border bg-card p-4 sm:p-5">
            <div className="flex items-baseline justify-between gap-3">
              <h2 id="floor-title" className="text-[21px] font-bold tracking-[-0.02em]">
                {run?.layout ? 'Dining room' : `Tables on camera ${run?.cameraId ?? ''}`}
              </h2>
              <p className="tnum text-sm text-muted-foreground">
                {run?.tables.length ?? 0} tables{run?.layout ? ' · illustrative plan' : ' · schematic, not to scale'}
              </p>
            </div>
            <StatusFloor mapClassName="max-h-[min(560px,calc(100dvh-410px))] min-h-[300px]" />
            <Legend />
          </section>
        </div>
      </DataGate>
    </main>
  )
}
