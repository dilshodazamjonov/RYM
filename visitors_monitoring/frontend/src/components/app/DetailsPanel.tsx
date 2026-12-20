import { Film } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { catalogEntry, type MediaEntry } from '@/data/api/catalog'
import { useMediaAvailability } from '@/data/api/useMediaAvailability'
import { clockLabel } from '@/domain/format'
import { useDetailsNotes } from '@/state/presentation'
import { useSession } from '@/state/session'
import { ApiBar, Diagnostics } from './DataState'
import { SharedSessionBar } from './SharedSessionBar'

function Row({ term, children }: { term: string; children: React.ReactNode }) {
  return (
    <div className="grid grid-cols-[120px_1fr] gap-2 py-1.5 text-sm">
      <dt className="text-muted-foreground">{term}</dt>
      <dd className="min-w-0 break-words">{children}</dd>
    </div>
  )
}

const NO_MEDIA: MediaEntry[] = []

/** Every verified recording of the run, including the older renders the presentation avoids. */
function Recordings({ media }: { media: MediaEntry[] }) {
  const { present, offered, checking } = useMediaAvailability(media)
  // Replay is no longer a workspace: the default recording opens in Floor analytics, Camera view.
  const open = () => {
    const url = new URL(window.location.href)
    url.searchParams.set('layer', 'camera')
    url.hash = '#/floor'
    window.location.assign(url)
  }
  return (
    <section aria-labelledby="d-media" className="flex flex-col gap-2" data-testid="details-recordings">
      <h3 id="d-media" className="text-[15px] font-bold">
        Recordings
      </h3>
      <ul className="flex flex-col gap-3">
        {media.map((m) => (
          <li key={m.file} className="flex flex-col gap-1 rounded-lg border p-3 text-sm" data-file={m.file}>
            <span className="font-semibold">
              {m.label}
              {m.primary ? ' · default' : ''}
            </span>
            <span className="text-muted-foreground">
              {m.file} · offset {m.offsetMs} ms · {clockLabel(m.coverage[0])}–{clockLabel(m.coverage[1])}
            </span>
            <span className="text-muted-foreground">{m.evidence}</span>
            {m.conflictingCounters && (
              <span className="font-semibold text-check" data-testid="conflict-warning">
                Warning: {m.overlayNote}
              </span>
            )}
            {checking ? null : m.primary && offered.includes(m) ? (
              <Button size="sm" variant="outline" className="self-start" onClick={open}>
                <Film data-icon="inline-start" />
                Open in Floor analytics
              </Button>
            ) : present.has(m.file) ? (
              <span className="text-muted-foreground">Available; not the default recording.</span>
            ) : (
              <span className="text-muted-foreground">Not available here.</span>
            )}
          </li>
        ))}
      </ul>
    </section>
  )
}

/** Technical details kept out of the main screens: ids, counts, checks, diagnostics. */
const ms = (v: number | null | undefined) => (v === null || v === undefined ? '—' : `${v.toLocaleString('en-US')} ms`)

/** Producer values per cleaning request, exactly as received (technical; never on the main screens). */
function CleaningTiming() {
  const { run, projection } = useSession()
  if (!run || !projection || projection.incidents.length === 0) return null
  const raw = new Map(run.timeline.events.map((e) => [e.event_id, e]))
  return (
    <section aria-labelledby="d-timing" className="flex flex-col gap-2" data-testid="details-cleaning-timing">
      <h3 id="d-timing" className="text-[15px] font-bold">
        Cleaning timing (producer values)
      </h3>
      {projection.incidents.map((i) => {
        const opened = raw.get(i.openedEventId)
        const legacy = opened && 'producer_ts_ms' in opened ? opened.producer_ts_ms : undefined
        return (
          <dl key={i.key} className="divide-y text-sm" data-incident={i.incidentId}>
            <Row term="Request">{`${i.tableId} · ${i.incidentId} · ${i.status}`}</Row>
            <Row term="Alert duration_ms (observed dirty time)">{ms(i.reportedOpenDurationMs)}</Row>
            <Row term="Resolution duration_ms (dirty start → clear start)">{ms(i.reportedResolvedDurationMs)}</Row>
            <Row term="Producer dirty_since / departure / arrival">{`${ms(i.producerDirtySinceMs)} / ${ms(i.departureMs)} / ${ms(i.arrivalMs)}`}</Row>
            <Row term="Clear surface first seen (clear_since)">{ms(i.clearSinceMs)}</Row>
            <Row term="Camera could not see the table">{ms(i.unobservedMs)}</Row>
            {legacy !== undefined && <Row term="Pre-1.1 alert time (corrected −2 frames)">{ms(legacy)}</Row>}
          </dl>
        )
      })}
    </section>
  )
}

export function DetailsPanel() {
  const { run, sourceKind, analytics, shared, staffMode, clock } = useSession()
  const entry = catalogEntry(run?.runId)
  const notes = useDetailsNotes()
  const media = sourceKind === 'api' ? (entry?.media ?? NO_MEDIA) : NO_MEDIA
  return (
    <div className="flex flex-col gap-5 px-4 pb-6" data-testid="details-panel">
      <section aria-labelledby="d-source" className="flex flex-col gap-2">
        <h3 id="d-source" className="text-[15px] font-bold">
          Data source
        </h3>
        <p className="text-sm text-muted-foreground">{run?.provenance.detail ?? 'No data loaded.'}</p>
        {entry && entry.description !== run?.provenance.detail && <p className="text-sm text-muted-foreground">{entry.description}</p>}
        <dl className="divide-y">
          <Row term="Run">{run?.runId ?? '—'}</Row>
          <Row term="Camera">{run?.cameraId ?? '—'}</Row>
          <Row term="Events">{run ? run.timeline.events.length : '—'}</Row>
          <Row term="Timeline">
            {run ? `${clockLabel(0)}–${clockLabel(run.durationMs)} · ${run.durationNote}` : '—'}
          </Row>
          <Row term="Playhead">{clockLabel(clock.atMs)}</Row>
        </dl>
      </section>
      {sourceKind === 'api' && (
        <section aria-labelledby="d-api" className="flex flex-col gap-2">
          <h3 id="d-api" className="text-[15px] font-bold">
            API checks
          </h3>
          <ApiBar />
          <dl className="divide-y">
            <Row term="Analytics">
              {analytics.snapshot
                ? `Snapshot at ${clockLabel(analytics.snapshot.asOfMs)} · ${analytics.snapshot.latencyMs} ms · ${analytics.requests} requests`
                : (analytics.error ?? 'Syncing…')}
            </Row>
            <Row term="Staff actions">
              {staffMode === 'shared'
                ? `Shared via API (session ${shared.sessionId})`
                : staffMode === 'needs-session'
                  ? 'API supports shared actions; no session yet'
                  : staffMode === 'checking'
                    ? 'Checking…'
                    : shared.support === 'error'
                      ? `Capability check failed: ${shared.supportError}`
                      : 'Shared actions are off on this API; actions stay in this browser'}
            </Row>
          </dl>
          <SharedSessionBar />
        </section>
      )}
      {Object.entries(notes).map(([key, note]) => (
        <section key={key} aria-labelledby={`d-note-${key}`} className="flex flex-col gap-2" data-testid={`details-note-${key}`}>
          <h3 id={`d-note-${key}`} className="text-[15px] font-bold">
            {note.title}
          </h3>
          <dl className="divide-y">
            {note.rows.map(([term, value]) => (
              <Row key={term} term={term}>
                {value}
              </Row>
            ))}
          </dl>
          {note.lines && note.lines.length > 0 && (
            <ul className="flex list-disc flex-col gap-1 pl-5 text-sm text-muted-foreground">
              {note.lines.map((l) => (
                <li key={l}>{l}</li>
              ))}
            </ul>
          )}
        </section>
      ))}
      {media.length > 0 && <Recordings media={media} />}
      <CleaningTiming />
      <section aria-labelledby="d-diag" className="flex flex-col gap-2">
        <h3 id="d-diag" className="text-[15px] font-bold">
          Diagnostics
        </h3>
        <Diagnostics />
      </section>
      <section aria-labelledby="d-keys" className="flex flex-col gap-1 text-sm">
        <h3 id="d-keys" className="text-[15px] font-bold">
          Keyboard
        </h3>
        <p className="text-muted-foreground">Replay: Space play or pause, ← and → seek 5 s. Scrubber: arrows 1 s, Home, End.</p>
      </section>
    </div>
  )
}
