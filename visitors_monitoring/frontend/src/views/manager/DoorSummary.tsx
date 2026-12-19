import { useState } from 'react'
import { DoorOpen, FlaskConical, Footprints, LogOut, ShoppingBag } from 'lucide-react'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group'
import { Bars } from '@/components/app/ArrivalsChart'
import { HeatmapPanel } from '@/components/app/HeatmapPanel'
import { StatCard, StatRow } from '@/components/app/StatCard'
import { catalogEntry } from '@/data/api/catalog'
import { cameraAt } from '@/data/api/analytics'
import { isVisitorEvent } from '@/domain/events'
import { metricName } from '@/data/api/snapshotMetrics'
import { useHeatmap } from '@/data/api/useHeatmap'
import type { ChartSeries } from '@/domain/metrics'
import { clockLabel, durationLabel } from '@/domain/format'
import { useSession } from '@/state/session'

type Series = 'entries' | 'counter'

/** Café door manager view: monitored-door entries, counter interactions, arrivals and movement. */
export default function DoorSummary() {
  const { analytics, run, shared } = useSession()
  const [series, setSeries] = useState<Series>('entries')
  const snap = analytics.snapshot
  const heat = useHeatmap(shared.support === 'supported', run?.runId ?? null, run?.cameraId ?? null, snap?.asOfMs ?? null)
  if (!run) return null
  if (!snap) {
    return (
      <p className="rounded-2xl border bg-card p-5 text-sm text-muted-foreground" role="status">
        {analytics.error ? `Backend analytics failed: ${analytics.error}` : 'Loading the summary from the API…'}
      </p>
    )
  }
  const at = clockLabel(snap.asOfMs)
  const cam = cameraAt(snap, run.cameraId, run.timeline.events.some(isVisitorEvent))
  const entry = catalogEntry(run.runId)
  const ts = snap.timeseries
  const bucket = durationLabel(ts.bucket_ms)
  const chart: ChartSeries = {
    status: 'value',
    unit: 'count',
    provenance: 'api',
    binLabel: bucket,
    bins: ts.buckets.map((b) => ({ label: clockLabel(b.start_ms), value: series === 'entries' ? b.entries : b.cashier_visits })),
  }
  const total = chart.bins.reduce((s, b) => s + b.value, 0)
  // With the 5B.2 routes on, the heatmap is shown and journeys exist in the backend; the
  // 5B.1 visitors route still lists them with its older reasons, so only keep what is truly absent.
  const unavailable =
    shared.support === 'supported'
      ? snap.visitors.unavailable_metrics
          .filter((u) => u.metric !== 'visitor_movement_heatmap')
          .map((u) => ({
            ...u,
            reason: entry?.synthetic
              ? 'Not shown: the synthetic sample only demonstrates the screens and carries no measured figure.'
              : u.metric.startsWith('queue')
                ? 'Queue figures are diagnostic on this camera (Stage 4C evaluation).'
                : 'Not shown here: this recording has no completed entry-to-exit journeys at the monitored door.',
          }))
      : snap.visitors.unavailable_metrics
  return (
    <>
      {entry?.synthetic && (
        <Alert data-testid="synthetic-notice">
          <FlaskConical />
          <AlertTitle>Synthetic sample · not camera data</AlertTitle>
          <AlertDescription>{entry.description}</AlertDescription>
        </Alert>
      )}
      <StatRow label="Café door figures">
        <StatCard
          testId="kpi-entries"
          icon={DoorOpen}
          title={entry?.synthetic ? 'Entries · door' : 'Entries · monitored right door'}
          value={cam ? cam.entries : 'Unavailable'}
          tone={cam ? 'default' : 'unavailable'}
          caption={cam ? (cam.entries === 0 ? `No entries yet by ${at}` : 'Confirmed line crossings, not unique visitors') : `No visitor events for camera ${run.cameraId}`}
        />
        <StatCard
          testId="kpi-counter"
          icon={ShoppingBag}
          title="Counter interactions"
          value={cam ? cam.cashier_visit_events : 'Unavailable'}
          tone={cam ? 'default' : 'unavailable'}
          caption={cam ? `${cam.tracks_with_cashier_visit} tracker identities · events, not purchases` : undefined}
        />
        <StatCard
          testId="kpi-exits"
          icon={LogOut}
          title="Exits (low confidence)"
          value={cam ? cam.exits : 'Unavailable'}
          tone="diagnostic"
          caption={entry?.synthetic ? 'Scripted exits in the synthetic sample' : 'Diagnostic only: exit detection is unreliable at this door'}
        />
        <StatCard
          testId="kpi-movement"
          icon={Footprints}
          title="Movement observed"
          value={heat.heatmap ? `${Math.round(heat.heatmap.total_person_seconds).toLocaleString('en-US')} s` : heat.status === 'error' ? 'Unavailable' : '…'}
          tone={heat.status === 'error' ? 'unavailable' : 'default'}
          caption={heat.heatmap ? `Person-seconds of tracker identities, 0:00–${clockLabel(heat.heatmap.included_until_ms)}` : heat.error ?? 'Loading…'}
        />
      </StatRow>
      <div className="grid gap-4 lg:grid-cols-[6fr_5fr] [&>*]:min-w-0">
        <section aria-labelledby="arrivals-title" className="flex min-h-0 flex-col gap-3 rounded-2xl border bg-card p-5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <h2 id="arrivals-title" className="text-[21px] font-bold tracking-[-0.02em]">
              {series === 'entries' ? 'Arrivals' : 'Counter interactions'}
            </h2>
            <ToggleGroup
              type="single"
              variant="segment"
              size="segment"
              spacing={1}
              value={series}
              onValueChange={(v) => v && setSeries(v as Series)}
              aria-label="Series"
              className="w-[300px] max-w-full"
            >
              <ToggleGroupItem value="entries">Entries</ToggleGroupItem>
              <ToggleGroupItem value="counter">Counter</ToggleGroupItem>
            </ToggleGroup>
          </div>
          <p className="text-[15px] text-muted-foreground" data-testid="arrivals-summary">
            {total === 0
              ? series === 'entries'
                ? `No entries yet by ${at}.`
                : `No counter interactions yet by ${at}.`
              : `${total} ${series === 'entries' ? (total === 1 ? 'entry' : 'entries') : total === 1 ? 'interaction' : 'interactions'} in ${bucket} buckets, 0:00–${at}.`}
          </p>
          <div className="min-h-0">
            <Bars series={chart} label={`${series === 'entries' ? 'Entries' : 'Counter interactions'} per ${bucket}, 0:00 to ${at}`} />
          </div>
          {unavailable.length > 0 && (
            <details className="text-xs text-muted-foreground">
              <summary className="cursor-pointer font-semibold">Not shown: {unavailable.map((u) => metricName(u.metric).toLowerCase()).join(', ')}</summary>
              <ul className="mt-1 flex flex-col gap-0.5">
                {unavailable.map((u) => (
                  <li key={u.metric}>
                    <span className="font-semibold">{metricName(u.metric)}:</span> {u.reason}
                  </li>
                ))}
              </ul>
            </details>
          )}
          <p className="text-xs text-muted-foreground">
            {entry?.synthetic ? 'Synthetic sample replayed, not camera data.' : 'Recorded data replayed.'} Counts are events at one monitored door, not unique visitors, sales, conversion or occupancy.
          </p>
        </section>
        <HeatmapPanel state={heat} cameraId={run.cameraId} />
      </div>
      {entry?.evaluation && (
        <section aria-labelledby="eval-title" className="rounded-2xl border border-dashed bg-card p-5" data-testid="evaluation">
          <h2 id="eval-title" className="text-[17px] font-bold">
            Evaluation material · {entry.evaluation.title}
          </h2>
          <ul className="mt-2 flex list-disc flex-col gap-1 pl-5 text-sm">
            {entry.evaluation.lines.map((l) => (
              <li key={l}>{l}</li>
            ))}
          </ul>
          <p className="mt-2 text-xs text-muted-foreground">{entry.evaluation.source}</p>
        </section>
      )}
    </>
  )
}
