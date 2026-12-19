import { useEffect, useState } from 'react'
import { FlaskConical } from 'lucide-react'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { CafeMap, type Focus, type MapLayer } from '@/components/app/CafeMap'
import { parseMapLayer } from '@/components/app/mapLayer'
import { ActivityList, VisitorCards } from '@/components/app/VisitorActivity'
import { catalogEntry } from '@/data/api/catalog'
import { cameraAt } from '@/data/api/analytics'
import { metricName } from '@/data/api/snapshotMetrics'
import { useHeatmap } from '@/data/api/useHeatmap'
import { useMediaAvailability } from '@/data/api/useMediaAvailability'
import { counterMaskSummary, layoutFor } from '@/data/layouts/g421'
import { zoneRows } from '@/domain/zoneTraffic'
import { isVisitorEvent } from '@/domain/events'
import { clockLabel } from '@/domain/format'
import { requestFootage, setDetailsNote } from '@/state/presentation'
import { useSession } from '@/state/session'

const NO_MEDIA: never[] = []

function urlLayer(): MapLayer {
  return parseMapLayer(new URLSearchParams(window.location.search).get('layer'))
}

/** Keeps the map layer in the URL without touching the playhead (t), session or run. */
function useMapLayer(): [MapLayer, (l: MapLayer) => void] {
  const [layer, setLayer] = useState<MapLayer>(urlLayer)
  const set = (l: MapLayer) => {
    const url = new URL(window.location.href)
    if (l === 'traffic') url.searchParams.delete('layer')
    else url.searchParams.set('layer', l)
    window.history.replaceState(null, '', url)
    setLayer(l)
  }
  return [layer, set]
}

/**
 * Café Manager: entries and counter visits, the latest activity and where people spent time.
 * Exits, lost tracks, raw units and caveats are handed to the Details panel.
 */
export default function DoorSummary() {
  const { analytics, run, shared, clock, managerAtMs } = useSession()
  const [layer, setLayer] = useMapLayer()
  const [focus, setFocus] = useState<Focus>(null)
  const snap = analytics.snapshot
  const heatEnabled = shared.support === 'supported'
  const heat = useHeatmap(heatEnabled, run?.runId ?? null, run?.cameraId ?? null, snap?.asOfMs ?? null)
  const entry = catalogEntry(run?.runId)
  const media = useMediaAvailability(entry?.media ?? NO_MEDIA)
  const camera = media.offered.find((m) => m.primary) ?? null
  const layout = layoutFor(entry?.layout, run?.cameraId, heat.heatmap?.coverage.config)
  const cam = snap && run ? cameraAt(snap, run.cameraId, run.timeline.events.some(isVisitorEvent)) : undefined
  const h = heat.heatmap
  const j = heat.journeys

  // Technical detail for the Details panel only.
  useEffect(() => {
    if (!run) return
    setDetailsNote(
      'visitors',
      snap
        ? {
            title: 'Visitor events (technical)',
            rows: [
              ['Camera', run.cameraId],
              ['As of', clockLabel(snap.asOfMs)],
              ['Exits', cam ? `${cam.exits} (low confidence, not shown on Manager)` : 'Unavailable'],
              ['Lost tracks', cam ? `${cam.track_lost_events} (a lost track is not an exit)` : 'Unavailable'],
              ['Counter visits', cam ? `${cam.cashier_visit_events} events from ${cam.tracks_with_cashier_visit} tracker identities` : 'Unavailable'],
            ],
            lines: [
              ...(entry?.diagnostics ?? []),
              ...snap.visitors.unavailable_metrics
                .filter((u) => u.metric !== 'visitor_movement_heatmap')
                .map((u) => `Not shown: ${metricName(u.metric).toLowerCase()}.`),
              ...(entry?.evaluation ? [`${entry.evaluation.title}: ${entry.evaluation.lines.join(' ')} (${entry.evaluation.source})`] : []),
            ],
          }
        : null,
    )
    setDetailsNote(
      'heatmap',
      h
        ? {
            title: 'Time spent (raw)',
            rows: [
              ['Total', `${h.total_person_seconds.toLocaleString('en-US', { minimumFractionDigits: 1, maximumFractionDigits: 1 })} person-seconds`],
              ['Busiest cell', `${h.max_cell_person_seconds} person-seconds`],
              ['Window', `${clockLabel(h.window_from_ms)}–${clockLabel(h.included_until_ms)}, ${h.bins_included} one-second bins`],
              ['Grid', `${h.grid.width}×${h.grid.height}, ${h.grid.origin.replace('_', '-')} origin, normalised image coordinates`],
              ['Mass check', h.mass_check.equal ? `cells sum equals the independent sum (${h.mass_check.cells_sum_ms} ms)` : 'MISMATCH'],
              ['Layout config', h.coverage.config ?? '—'],
            ],
            lines: [
              layout
                ? 'The café layout is approximate: rectangles placed on frames of this camera, in its own perspective. The heat cells are the API grid on the same frame.'
                : 'No layout drawing matches this camera; heat is shown on the camera grid only.',
              ...(layout
                ? (() => {
                    const m = counterMaskSummary(layout, h.cells)
                    return [
                      `Counter mask (drawing only): ${m.cells} cells with ${m.personSeconds} person-seconds inside or behind the service counter are not drawn. The data and every total are unchanged.`,
                      'Not drawn: the area hidden by the sign in the foreground (no observations there).',
                    ]
                  })()
                : []),
              ...h.filters.map((f) => `Filter: ${f}`),
            ],
          }
        : null,
    )
  }, [run, snap, cam, h, entry, layout])
  useEffect(() => {
    if (!j) {
      setDetailsNote('traffic', null)
      return
    }
    const rows = zoneRows(j, h, layout !== null, cam?.cashier_visit_events ?? null)
    const fmt = (ms: number) => `${(ms / 1000).toLocaleString('en-US', { maximumFractionDigits: 1 })} s`
    setDetailsNote('traffic', {
      title: 'Visits and coverage by area (raw)',
      rows: [
        ...rows.map((r): [string, string] => [
          r.label,
          `${r.visits} qualified stays · ${r.trackerIds} tracker identities · dwell ${fmt(r.dwellMs)}${
            r.locatedMs === null ? '' : ` · located ${fmt(r.locatedMs)}${r.locatedShare === null ? '' : ` (${Math.round(r.locatedShare * 100)}%)`}`
          }`,
        ]),
        ...j.zones
          .filter((z) => !rows.some((r) => r.zoneId === z.zone_id))
          .map((z): [string, string] => [`${z.zone_id} (diagnostic)`, `${z.qualified_stays} stays · ${z.tracker_identities} tracker identities · not shown on the map`]),
        ['As of', clockLabel(j.timeline.as_of_ms)],
      ],
      lines: [
        'Traffic counts the API’s qualified zone stays (journeys endpoint): a stay counts once it lasted 3 s at the counter, 2 s elsewhere. Repeat visits count again; tracker identities are not people.',
        'The service counter uses its counter visit events instead (as the Counter visits card does). The producer dates each at the start of the stay, so during the replay it can lead the qualified-stay count by one for up to 3 s; over the whole recording both are equal.',
        'Located time is the part of the dwell with a reliable floor position (the heatmap’s spatial bins tagged with the zone). Boxes cut off at the frame edge still count as counter presence but have no floor position, so they are not drawn. No position is invented for them.',
        'The queue zone is a diagnostic (queue size was underestimated in the Stage 4C evaluation) and is not shown as a business area.',
      ],
    })
  }, [j, h, layout, cam])
  useEffect(
    () => () => {
      setDetailsNote('visitors', null)
      setDetailsNote('heatmap', null)
      setDetailsNote('traffic', null)
    },
    [],
  )

  if (!run) return null
  if (!snap) {
    return (
      <p className="rounded-2xl border bg-card p-5 text-sm text-muted-foreground" role="status">
        {analytics.error ? `Live figures could not be loaded: ${analytics.error}` : 'Loading the summary…'}
      </p>
    )
  }

  const watch = (tsMs: number) => {
    if (!camera) return
    clock.seek(tsMs)
    requestFootage(camera.file)
    window.location.hash = '#/replay'
  }
  const entrance = layout ? 'Right entrance' : 'Monitored door'
  return (
    <>
      {entry?.synthetic && (
        <Alert data-testid="synthetic-notice">
          <FlaskConical />
          <AlertTitle>Synthetic sample · not camera data</AlertTitle>
          <AlertDescription>Scripted visitors for demonstration. No footage and no measured result.</AlertDescription>
        </Alert>
      )}
      {/* Phone: figures, map, activity. Laptop: figures and activity (40 %) beside the map (60 %). */}
      <div className="grid items-start gap-4 lg:grid-cols-[minmax(340px,2fr)_3fr] lg:grid-rows-[auto_1fr] [&>*]:min-w-0">
        <div className="lg:col-start-1 lg:row-start-1">
          <VisitorCards cam={cam} focus={focus} onFocus={setFocus} entranceLabel={entrance} missingReason="No visitor events for this camera" />
        </div>
        <div className="lg:col-start-2 lg:row-span-2 lg:row-start-1">
          <CafeMap
            layout={layout}
            heat={heat}
            heatUnavailable={heatEnabled ? null : 'this API does not serve the movement data.'}
            layer={layer}
            onLayer={setLayer}
            focus={focus}
            onFocus={setFocus}
            camera={camera}
            cameraMissing={!camera && media.missing.length > 0}
            atMs={managerAtMs}
            onWatch={camera ? watch : undefined}
            counterVisits={cam?.cashier_visit_events ?? null}
          />
        </div>
        <div className="flex flex-col gap-4 lg:col-start-1 lg:row-start-2">
          <ActivityList
            events={run.timeline.events}
            atMs={snap.asOfMs}
            focus={focus}
            onFocus={setFocus}
            camera={camera}
            onWatch={camera ? watch : undefined}
            entryText={layout ? 'Entry at right door' : 'Entry at door'}
          />
          <p className="text-xs text-muted-foreground">
            Counter visits are visits to the counter, not purchases. Entries are door crossings, not unique customers.
          </p>
        </div>
      </div>
    </>
  )
}
