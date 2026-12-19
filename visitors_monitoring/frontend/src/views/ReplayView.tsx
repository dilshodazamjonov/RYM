import { useEffect, useState } from 'react'
import { cn } from '@/lib/utils'
import { Badge } from '@/components/ui/badge'
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group'
import { DataGate } from '@/components/app/DataState'
import { EventLog } from '@/components/app/EventLog'
import { AttachFootageDialog, FootageStage, type Footage } from '@/components/app/FootageStage'
import { KpiStrip } from '@/components/app/Kpis'
import { ReplayTransport } from '@/components/app/ReplayTransport'
import { SharedSessionBar } from '@/components/app/SharedSessionBar'
import { TableScene } from '@/components/app/TableScene'
import { TaskQueue } from '@/components/app/TaskQueue'
import { tableKey } from '@/domain/events'
import { clockLabel, durationLabel, tableName } from '@/domain/format'
import type { IncidentView, TableView } from '@/domain/projection'
import { useSession } from '@/state/session'
import { catalogEntry, type MediaEntry } from '@/data/api/catalog'
import { useMediaAvailability } from '@/data/api/useMediaAvailability'
import { cameraAt } from '@/data/api/analytics'
import { isVisitorEvent } from '@/domain/events'
import { Button } from '@/components/ui/button'
import { Film } from 'lucide-react'

type Panel = 'staff' | 'manager'

const NO_MEDIA: MediaEntry[] = []

interface FocusState {
  table: TableView | undefined
  incident: IncidentView | undefined
  phase: string
  tone: 'good' | 'check' | 'progress' | 'unknown' | 'free'
  dot: string
}

function useFocus(): FocusState | null {
  const { run, projection } = useSession()
  if (!run || !projection || !run.focusTableId) return null
  const table = projection.tables.get(tableKey(run.runId, run.cameraId, run.focusTableId))
  const forTable = projection.incidents.filter((i) => i.tableId === run.focusTableId)
  const incident = forTable.find((i) => i.status !== 'resolved') ?? forTable.at(-1)
  const at = projection.atMs
  if (incident && incident.status !== 'resolved') {
    const since = `${clockLabel(at - incident.openedAtMs)} since alert`
    if (incident.cameraUnavailable) {
      const lost = table?.reason === 'camera_dropout'
      return { table, incident, phase: `${lost ? 'Camera view lost' : 'State unknown'} · ${since}`, tone: 'unknown', dot: '#c3ccd0' }
    }
    if (incident.status === 'acknowledged') return { table, incident, phase: 'In progress · waiting for a clear surface', tone: 'progress', dot: '#c9c2f5' }
    if (incident.status === 'review') return { table, incident, phase: 'Review · guests seated before clearing', tone: 'unknown', dot: '#c3ccd0' }
    return { table, incident, phase: `Needs clearing · ${since}`, tone: 'check', dot: '#ffbc75' }
  }
  switch (table?.state) {
    case 'occupied':
      return { table, incident, phase: 'Occupied', tone: 'good', dot: '#b2f0cd' }
    case 'dirty':
      return { table, incident, phase: 'Vacant · dishes left on the table', tone: 'check', dot: '#ffbc75' }
    case 'clear':
      return incident?.resolvedAtMs != null
        ? { table, incident, phase: 'Clear · confirmed by camera', tone: 'good', dot: '#b2f0cd' }
        : { table, incident, phase: 'Available', tone: 'free', dot: '#b2f0cd' }
    default:
      // Never observed yet, versus unknown after an observation (only a dropout reason means the view was lost).
      if (!table || table.sinceMs === null) return { table, incident, phase: 'Waiting for first observation', tone: 'unknown', dot: '#c3ccd0' }
      return {
        table,
        incident,
        phase: table.reason === 'camera_dropout' ? 'Unknown · camera view lost' : 'Unknown · state not reliable',
        tone: 'unknown',
        dot: '#c3ccd0',
      }
  }
}

function Stage() {
  const { run, sourceKind } = useSession()
  const focus = useFocus()
  const runKey = `${sourceKind}:${run?.runId ?? ''}:${run?.cameraId ?? ''}`
  const [attached, setAttached] = useState<{ key: string; footage: Footage } | null>(null)
  const footage = attached && attached.key === runKey ? attached.footage : null
  const setFootage = (f: Footage | null) => setAttached(f ? { key: runKey, footage: f } : null)
  // The object URL belongs to this state: revoke it when replaced, detached or unmounted.
  useEffect(() => {
    if (!footage) return
    return () => {
      if (footage.url.startsWith('blob:')) URL.revokeObjectURL(footage.url)
    }
  }, [footage])
  const entry = sourceKind === 'api' ? catalogEntry(run?.runId) : undefined
  const media = entry?.media ?? NO_MEDIA
  const { offered, missing, checking } = useMediaAvailability(media)
  if (!run) return null

  const target = { runId: run.runId, cameraId: run.cameraId, geometry: run.geometry, verifiedMedia: media }
  const footageAllowed = run.geometry !== null || sourceKind === 'api'
  if (footage && footageAllowed) {
    return <FootageStage footage={footage} target={target} onDetach={() => setFootage(null)} />
  }
  return (
    <div className="relative h-full w-full" data-testid="scene" data-state={focus?.table?.state ?? 'none'}>
      {focus ? (
        <TableScene
          state={focus.table?.state ?? 'unknown'}
          observed={(focus.table?.sinceMs ?? null) !== null}
          cameraLost={focus.table?.reason === 'camera_dropout'}
          accent={focus.tone}
          className="absolute inset-0"
        />
      ) : (
        <div className="grid h-full place-items-center bg-muted p-6 text-center text-muted-foreground">
          <div className="flex max-w-sm flex-col items-center gap-3">
            {entry?.synthetic && (
              <Badge variant="sample" data-testid="synthetic-badge">
                Synthetic sample · not camera data
              </Badge>
            )}
            <p className="text-[17px] font-semibold text-foreground">No table events on camera {run.cameraId}</p>
            <p className="text-sm" data-testid="media-state" data-media={checking ? 'checking' : offered.length ? 'available' : missing.length ? 'missing' : 'none'}>
              {offered.length
                ? 'Play the verified recording to follow this run.'
                : missing.length && !checking
                  ? 'The verified recording of this run is not on this machine (it stays local and is never committed). Open Manager for its visitor events.'
                  : entry?.synthetic
                    ? 'This synthetic sample has no footage. Open Manager for its visitor events and movement heatmap.'
                    : 'Open Manager for its visitor events.'}{' '}
              Nothing is illustrated without table events.
            </p>
            {offered.map((m) => (
              <Button
                key={m.file}
                size="lg"
                variant={m.offsetMs === 0 ? 'default' : 'outline'}
                className={m.offsetMs === 0 ? '' : 'hidden sm:inline-flex'}
                onClick={() => setFootage({ url: `/local-media/${m.file}`, name: m.file, offsetMs: m.offsetMs, verified: true, expected: m })}
              >
                <Film data-icon="inline-start" />
                {m.offsetMs === 0 ? 'Play the recording' : m.label}
              </Button>
            ))}
          </div>
        </div>
      )}
      {focus && (
        <div className="absolute top-3 left-3 flex flex-wrap gap-2 sm:top-4 sm:left-4">
          <span className="rounded-lg bg-primary px-3 py-1.5 text-[13px] font-semibold text-primary-foreground">Illustration, not camera footage</span>
        </div>
      )}
      {focus && run.focusTableId && (
        <SceneClock tableId={run.focusTableId} />
      )}
      {focus && (
        <p
          className="absolute bottom-3 left-1/2 flex max-w-[calc(100%-24px)] -translate-x-1/2 items-center gap-2.5 rounded-xl bg-primary px-4 py-2.5 text-[15px] font-semibold text-primary-foreground shadow-lg sm:bottom-5 sm:text-[17px]"
          data-testid="scene-status"
        >
          <span aria-hidden="true" className="size-3 shrink-0 rounded-full transition-colors duration-200" style={{ background: focus.dot }} />
          <span className="truncate">{focus.phase}</span>
        </p>
      )}
      {/* Announce phase changes only, not the ticking timer. */}
      <p className="sr-only" aria-live="polite">
        {focus ? focus.phase.split(' · ')[0] : ''}
      </p>
      {footageAllowed && (
        <div className="absolute right-3 bottom-3 flex flex-col items-end gap-2">
          {(focus ? offered : []).map((m) => (
            <Button
              key={m.file}
              size="lg"
              className={m.offsetMs === 0 ? '' : 'bg-card/95 text-foreground hover:bg-card'}
              variant={m.offsetMs === 0 ? 'default' : 'outline'}
              onClick={() => setFootage({ url: `/local-media/${m.file}`, name: m.file, offsetMs: m.offsetMs, verified: true, expected: m })}
            >
              <Film data-icon="inline-start" />
              {m.offsetMs === 0 ? 'Play the recording' : m.label}
            </Button>
          ))}
          <div className="hidden xl:block">
            <AttachFootageDialog target={target} onAttach={setFootage} />
          </div>
        </div>
      )}
    </div>
  )
}

function SceneClock({ tableId }: { tableId: string }) {
  const { clock } = useSession()
  return (
    <span className="tnum absolute top-3 right-3 rounded-lg bg-primary px-3 py-1.5 text-[14px] font-semibold text-primary-foreground sm:top-4 sm:right-4">
      <span className="hidden sm:inline">{tableName(tableId)} · </span>
      {clockLabel(clock.atMs)}
    </span>
  )
}

function FocusTiming() {
  const { run, projection } = useSession()
  const focus = useFocus()
  if (!run || !projection || !focus || !run.focusTableId) return null
  const at = projection.atMs
  const inc = focus.incident
  const dirtySince = focus.table?.dirtySinceMs ?? null
  const vacant = focus.table?.state === 'dirty' && dirtySince !== null ? at - dirtySince : null
  const sinceAlert = inc && inc.status !== 'resolved' ? at - inc.openedAtMs : null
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
          <dt className="text-[13px] text-muted-foreground">{cleared !== null && sinceAlert === null ? 'Alert to confirmed clear' : 'Time since alert'}</dt>
          <dd className="tnum text-[26px] font-bold tracking-[-0.03em]">
            {sinceAlert !== null ? clockLabel(sinceAlert) : cleared !== null ? durationLabel(cleared) : '—'}
          </dd>
        </div>
      </dl>
      <p className="mt-2 text-xs text-muted-foreground">Derived from event timestamps on the replay timeline.</p>
    </section>
  )
}

/** Café door runs: what has happened by the playhead (API snapshot) plus the event log. */
function DoorLive() {
  const { analytics, run } = useSession()
  const snap = analytics.snapshot
  const cam = snap && run ? cameraAt(snap, run.cameraId, run.timeline.events.some(isVisitorEvent)) : undefined
  const figures: [string, string, string][] = cam
    ? [
        [catalogEntry(run?.runId)?.synthetic ? 'Entries · door' : 'Entries · right door', String(cam.entries), cam.entries === 0 ? 'No entries yet' : 'Confirmed crossings'],
        ['Counter interactions', String(cam.cashier_visit_events), `${cam.tracks_with_cashier_visit} tracker identities`],
        ['Exits', String(cam.exits), 'Low confidence'],
      ]
    : []
  return (
    <section aria-labelledby="door-live-title" className="flex h-full min-h-0 flex-col gap-3 rounded-2xl border bg-card p-4"
      data-testid="door-live"
      data-as-of={snap?.asOfMs}
      data-entries={cam?.entries}
      data-counter={cam?.cashier_visit_events}
      data-exits={cam?.exits}
    >
      <h2 id="door-live-title" className="text-[17px] font-bold">
        At {snap ? clockLabel(snap.asOfMs) : '…'} on camera {run?.cameraId}
      </h2>
      {snap && !cam ? (
        <p className="text-sm text-muted-foreground">No visitor events yet.</p>
      ) : (
        <dl className="grid grid-cols-3 gap-2">
          {figures.map(([t, v, c]) => (
            <div key={t} className="rounded-xl bg-muted/60 p-3">
              <dt className="text-xs font-semibold text-muted-foreground">{t}</dt>
              <dd className="tnum text-[26px] leading-tight font-bold">{v}</dd>
              <dd className="text-xs text-muted-foreground">{c}</dd>
            </div>
          ))}
        </dl>
      )}
      <div className="-mr-2 min-h-0 flex-1 overflow-y-auto pr-2">
        <EventLog limit={10} />
      </div>
      <p className="text-xs text-muted-foreground">
        {catalogEntry(run?.runId)?.synthetic ? 'Synthetic sample replayed, not camera data.' : 'Recorded data replayed.'} Events, not unique visitors or purchases.
      </p>
    </section>
  )
}

function LeftPanel() {
  const { projection } = useSession()
  const [panel, setPanel] = useState<Panel>('staff')
  const active = projection?.incidents.filter((i) => i.status !== 'resolved').length ?? 0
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
            <SharedSessionBar />
            <TaskQueue compact />
            <EventLog limit={5} />
          </div>
        ) : (
          <div className="flex flex-col gap-3">
            <FocusTiming />
            <KpiStrip compact />
          </div>
        )}
      </div>
    </section>
  )
}

let autoplayed = false

export function ReplayView() {
  const { run, clock, sourceKind } = useSession()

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

  const meta = run?.tables.find((t) => t.tableId === run.focusTableId)
  return (
    <main className="mx-auto flex w-full max-w-[1720px] flex-col gap-4 px-4 py-4 sm:px-6 lg:h-[calc(100dvh-65px)] lg:px-8 lg:py-5">
      <div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-2">
        <div>
          <h1 className="text-[30px] leading-tight font-bold tracking-[-0.04em] text-balance sm:text-[34px]">{run && run.tables.length === 0 && sourceKind === 'api' ? 'Café replay' : 'Cleaning replay'}</h1>
          <p className="text-[15px] text-muted-foreground sm:text-base">
            {run?.focusTableId
              ? `${tableName(run.focusTableId)}${meta?.zone ? ` · ${meta.zone}` : ''}`
              : run
                ? `Camera ${run.cameraId} · visitor events only, no tables`
                : 'No run selected'}
            {run && <span className="hidden sm:inline"> · {run.title}</span>}
          </p>
        </div>
        <div className="flex items-center gap-3">
          <p className="hidden max-w-[460px] text-right text-sm text-muted-foreground lg:block">{run?.provenance.detail}</p>
          <Badge variant="replay">Replay</Badge>
        </div>
      </div>
      <DataGate>
        <div className="grid min-h-0 flex-1 gap-4 lg:grid-cols-[minmax(360px,2fr)_3fr]">
          <div className="order-2 min-w-0 min-h-0 lg:order-1 lg:h-full">
            {run && run.tables.length === 0 && sourceKind === 'api' ? <DoorLive /> : <LeftPanel />}
          </div>
          <div className="order-1 aspect-[780/439] min-w-0 min-h-0 overflow-hidden rounded-2xl border bg-card lg:order-2 lg:aspect-auto">
            <Stage />
          </div>
        </div>
        <ReplayTransport />
      </DataGate>
    </main>
  )
}
