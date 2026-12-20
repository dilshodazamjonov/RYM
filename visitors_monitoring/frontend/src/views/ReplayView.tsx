import { useEffect, useState } from 'react'
import { cn } from '@/lib/utils'
import { Badge } from '@/components/ui/badge'
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group'
import { DataGate } from '@/components/app/DataState'
import { EventLog } from '@/components/app/EventLog'
import { KpiStrip } from '@/components/app/Kpis'
import { ReplayTransport } from '@/components/app/ReplayTransport'
import { SharedSessionBar } from '@/components/app/SharedSessionBar'
import { ScopeLine } from '@/components/app/ScopeLine'
import { TableStage } from '@/components/app/TableStage'
import { useTableFocus } from '@/components/app/tableFocus'
import { DoorReplay } from '@/views/replay/DoorReplay'
import { TaskQueue } from '@/components/app/TaskQueue'
import { useCleaningDemo } from '@/demo/DemoProvider'
import { isVisitorEvent } from '@/domain/events'
import { clockLabel, durationLabel, tableName } from '@/domain/format'
import { isEnded } from '@/domain/projection'
import { useSession } from '@/state/session'

type Panel = 'staff' | 'manager'


function FocusTiming() {
  const { run, projection } = useSession()
  const focus = useTableFocus()
  if (!run || !projection || !focus || !run.focusTableId) return null
  const at = projection.atMs
  const inc = focus.incident
  const dirtySince = focus.table?.dirtySinceMs ?? null
  const vacant = focus.table?.state === 'dirty' && dirtySince !== null ? at - dirtySince : null
  const sinceAlert = inc && !isEnded(inc.status) ? at - inc.openedAtMs : null
  const cleared = inc?.resolvedAtMs != null ? inc.resolvedAtMs - inc.openedAtMs : null
  return (
    <section
      aria-label={`${tableName(run.focusTableId)} timing`}
      className={cn(
        'rounded-2xl border p-4 transition-colors duration-200',
        focus.tone === 'check' && 'border-check-edge/50 bg-check-soft',
        focus.tone === 'progress' && 'border-progress-edge/50 bg-progress-soft',
        focus.tone === 'unknown' && 'border-unknown-edge/50 bg-unknown-soft',
        (focus.tone === 'good' || focus.tone === 'free') && 'bg-good-soft/60',
      )}
    >
      <h3 className="text-[16px] font-bold">
        {tableName(run.focusTableId)} · <span className="font-semibold">{focus.phase}</span>
      </h3>
      <dl className="mt-3 grid grid-cols-2 gap-3">
        <div>
          <dt className="text-[13px] text-muted-foreground">Vacant and uncleared</dt>
          <dd className="tnum text-[26px] font-bold tracking-[-0.03em]">{vacant === null ? '—' : clockLabel(vacant)}</dd>
        </div>
        <div>
          <dt className="text-[13px] text-muted-foreground">{cleared !== null && sinceAlert === null ? 'Alert to camera confirmation' : 'Time since alert'}</dt>
          <dd className="tnum text-[26px] font-bold tracking-[-0.03em]">
            {sinceAlert !== null ? clockLabel(sinceAlert) : cleared !== null ? durationLabel(cleared) : '—'}
          </dd>
        </div>
      </dl>
      <p className="mt-2 text-xs text-muted-foreground">Derived from event timestamps on the replay timeline.</p>
    </section>
  )
}

/** Stage 8B: door and counter events of the same verified recording, up to the playhead. */
function DoorActivity() {
  const { run, projection } = useSession()
  if (!run || !projection) return null
  const visitors = run.timeline.events.filter(isVisitorEvent)
  if (visitors.length === 0) return null
  const upTo = visitors.filter((e) => e.ts_ms <= projection.atMs)
  const count = (type: string) => upTo.filter((e) => e.type === type).length
  return (
    <section className="rounded-2xl border p-4" data-testid="door-activity" aria-label="Door and counter, same recording">
      <h3 className="text-[15px] font-bold">Door and counter · same recording</h3>
      <dl className="tnum mt-2 grid grid-cols-3 gap-2 text-center">
        <div>
          <dt className="text-xs text-muted-foreground">Entries</dt>
          <dd className="text-[22px] font-bold" data-testid="door-entries">{count('entered')}</dd>
        </div>
        <div>
          <dt className="text-xs text-muted-foreground">Exits</dt>
          <dd className="text-[22px] font-bold" data-testid="door-exits">{count('exited')}</dd>
        </div>
        <div>
          <dt className="text-xs text-muted-foreground">Counter visits</dt>
          <dd className="text-[22px] font-bold" data-testid="door-counter">{count('cashier_visited')}</dd>
        </div>
      </dl>
      <p className="mt-2 text-xs text-muted-foreground">Visitor events on the same timeline as the tables (recording identity verified at import).</p>
    </section>
  )
}

function LeftPanel() {
  const shiftReplay = useCleaningDemo().active // session controls live in Details during the shift replay
  const { projection } = useSession()
  const [panel, setPanel] = useState<Panel>('staff')
  const active = projection?.incidents.filter((i) => !isEnded(i.status)).length ?? 0
  return (
    <section aria-labelledby="panel-title" className="flex h-full min-h-0 flex-col gap-3 rounded-2xl border bg-card p-4">
      <h2 id="panel-title" className="sr-only">
        {panel === 'staff' ? 'Staff queue' : 'Manager summary'}
      </h2>
      <div className="flex items-center justify-between gap-3">
        <ToggleGroup
          type="single"
          variant="segment"
          size="segment"
          spacing={1}
          value={panel}
          onValueChange={(v) => v && setPanel(v as Panel)}
          aria-label="Panel view"
          className="w-full max-w-[260px]"
        >
          <ToggleGroupItem value="staff">Staff queue</ToggleGroupItem>
          <ToggleGroupItem value="manager">Manager</ToggleGroupItem>
        </ToggleGroup>
        <p className={cn("tnum shrink-0 whitespace-nowrap text-[15px] font-semibold", active ? 'text-check' : 'text-good')} aria-live="polite">
          {active} active
        </p>
      </div>
      <div className="-mr-2 min-h-0 flex-1 overflow-y-auto pr-2">
        {panel === 'staff' ? (
          <div className="flex flex-col gap-4">
            {!shiftReplay && <SharedSessionBar />}
            <TaskQueue compact />
            <EventLog limit={5} />
          </div>
        ) : (
          <div className="flex flex-col gap-3">
            <FocusTiming />
            <KpiStrip compact />
            <DoorActivity />
          </div>
        )}
      </div>
    </section>
  )
}

let autoplayed = false

export function ReplayView() {
  const { run, clock, sourceKind } = useSession()
  const demo = useCleaningDemo()

  // Like the design reference, the presentation starts playing at 5x once per page
  // load. ?autoplay=0 or reduced motion keeps it paused.
  useEffect(() => {
    if (autoplayed || !run) return
    autoplayed = true
    const params = new URLSearchParams(window.location.search)
    const off = params.get('autoplay') === '0' || params.has('t')
    const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches
    if (!off && !reduced && clock.atMs === 0) clock.play()
  }, [run, clock])

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement
      if (target.closest('input, textarea, select, button, [role="slider"], [role="button"], [role="radio"], [role="tab"], [contenteditable]')) return
      if (e.key === ' ') {
        e.preventDefault()
        clock.toggle()
      } else if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
        e.preventDefault()
        clock.seek(clock.atMs + (e.key === 'ArrowLeft' ? -5000 : 5000))
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [clock])

  const isDoor = run !== null && run.tables.length === 0 && sourceKind === 'api'
  return (
    <main className="mx-auto flex w-full max-w-[1720px] flex-col gap-4 px-4 py-4 sm:px-6 lg:h-[calc(100dvh-65px)] lg:px-8 lg:py-5">
      <div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-2">
        <div>
          <h1 className="text-[30px] leading-tight font-bold tracking-[-0.04em] text-balance sm:text-[34px]">{isDoor ? 'Café replay' : 'Cleaning replay'}</h1>
          <ScopeLine view="replay" />
        </div>
        <Badge variant="replay">Replay</Badge>
      </div>
      <DataGate>
        {isDoor ? (
          <DoorReplay />
        ) : (
          <div className="grid min-h-0 flex-1 gap-4 lg:grid-cols-[minmax(360px,2fr)_3fr]">
            <div className="order-2 min-w-0 min-h-0 lg:order-1 lg:h-full">
              <LeftPanel />
            </div>
            <div className="order-1 aspect-[780/439] min-w-0 min-h-0 overflow-hidden rounded-2xl border bg-card lg:order-2 lg:aspect-auto">
              {/* The cleaning demo never puts its scripted tasks over real footage. */}
              <TableStage allowFootage={!demo.active} />
            </div>
          </div>
        )}
        <ReplayTransport />
      </DataGate>
    </main>
  )
}
