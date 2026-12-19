import { catalogEntry } from '@/data/api/catalog'
import { clockLabel } from '@/domain/format'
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

/** Technical details kept out of the main screens: ids, counts, checks, diagnostics. */
export function DetailsPanel() {
  const { run, sourceKind, analytics, shared, staffMode, clock } = useSession()
  const entry = catalogEntry(run?.runId)
  return (
    <div className="flex flex-col gap-5 px-4 pb-6" data-testid="details-panel">
      <section aria-labelledby="d-source" className="flex flex-col gap-2">
        <h3 id="d-source" className="text-[15px] font-bold">
          Data source
        </h3>
        <p className="text-sm text-muted-foreground">{run?.provenance.detail ?? 'No data loaded.'}</p>
        {entry && <p className="text-sm text-muted-foreground">{entry.description}</p>}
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
