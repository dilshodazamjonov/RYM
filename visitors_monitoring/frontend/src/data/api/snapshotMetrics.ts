/**
 * Manager metrics in Backend API mode, taken only from a verified analytics
 * snapshot (never from a projection ahead of the playhead, never from samples).
 */
import type { LoadedRun } from '@/data/types'
import { clockLabel, durationLabel } from '@/domain/format'
import type { ChartSeries, ManagerMetrics, Metric, VisitorEventSummary } from '@/domain/metrics'
import type { AnalyticsSnapshot } from './analytics'

const METRIC_NAMES: Record<string, string> = {
  completed_visitor_journey_duration: 'Journey duration',
  verified_journey_completeness: 'Journey completeness',
  queue_waiting_duration: 'Queue wait',
  queue_abandonment: 'Queue abandonment',
  complete_journeys_without_counter_interaction: 'Journeys without a counter interaction',
  visitor_movement_heatmap: 'Movement heatmap',
}

export function metricName(metric: string): string {
  return METRIC_NAMES[metric] ?? metric.replace(/_/g, ' ')
}

function unavailableAll(reason: string): ManagerMetrics {
  const u: Metric = { status: 'unavailable', reason }
  const chart: ChartSeries = { status: 'unavailable', bins: [], unit: 'count', provenance: 'api', reason, binLabel: '' }
  return {
    entries: u,
    queueWait: u,
    occupied: u,
    timeToClear: u,
    entriesChart: chart,
    queueChart: { ...chart, unit: 'seconds' },
    tablesChart: chart,
    counter: { status: 'unavailable', provenance: 'api', completeJourneys: 0, reachedCounter: 0, incomplete: 0, unknown: 0, reason },
    utilization: { provenance: 'api', entries: [] },
    snapshotAsOfMs: null,
  }
}

export function managerMetricsFromSnapshot(run: LoadedRun, snap: AnalyticsSnapshot | null, error: string | null): ManagerMetrics {
  if (!snap) {
    return unavailableAll(error ? `Backend analytics failed: ${error}` : 'Waiting for the first backend snapshot…')
  }
  const { overview, tables, timeseries, visitors } = snap
  const at = clockLabel(snap.asOfMs)
  const counts = overview.tables
  const cleaning = overview.cleaning

  const occupied: Metric =
    counts.monitored_tables === 0
      ? { status: 'unavailable', reason: `No table events or inventory for camera ${run.cameraId}.` }
      : {
          status: 'value',
          value: `${counts.occupied} / ${counts.monitored_tables}`,
          caption: `${cleaning.active_incidents} awaiting checks · ${counts.available} available · ${counts.unknown} unknown`,
          provenance: 'api',
        }

  const a2r = cleaning.alert_to_resolution
  const timeToClear: Metric =
    counts.monitored_tables === 0 && cleaning.incidents_total === 0
      ? { status: 'unavailable', reason: `No cleaning events for camera ${run.cameraId}.` }
      : a2r.count === 0 || a2r.mean_ms === null
        ? { status: 'empty', value: '—', caption: `No incident resolved by ${at}`, provenance: 'api' }
        : {
            status: 'value',
            value: durationLabel(a2r.mean_ms),
            caption: `${a2r.count} resolved · alert to camera-confirmed clear, not hands-on cleaning time`,
            provenance: 'api',
          }

  const cam = visitors.cameras.find((c) => c.camera_id === run.cameraId)
  const unavailable = visitors.unavailable_metrics.map((m) => ({ metric: metricName(m.metric), reason: m.reason }))
  const noVisitors = `No visitor-pipeline events for camera ${run.cameraId} in this run.`
  const entries: Metric = cam
    ? { status: 'value', value: String(cam.entries), caption: `Entry crossing events at monitored gates · ${cam.exits} exit ${cam.exits === 1 ? 'event' : 'events'}`, provenance: 'api' }
    : { status: 'unavailable', reason: noVisitors }
  const queueReason = visitors.unavailable_metrics.find((m) => m.metric === 'queue_waiting_duration')?.reason ?? 'Not provided by the backend.'
  const queueWait: Metric = { status: 'unavailable', reason: queueReason }

  const bucketLabel = durationLabel(timeseries.bucket_ms)
  const bins = (pick: (b: (typeof timeseries.buckets)[number]) => number) =>
    timeseries.buckets.map((b) => ({ label: clockLabel(b.start_ms), value: pick(b) }))
  const entriesChart: ChartSeries = cam
    ? { status: 'value', bins: bins((b) => b.entries), unit: 'count', provenance: 'api', binLabel: bucketLabel }
    : { status: 'unavailable', bins: [], unit: 'count', provenance: 'api', reason: noVisitors, binLabel: '' }
  const queueChart: ChartSeries = { status: 'unavailable', bins: [], unit: 'seconds', provenance: 'api', reason: queueReason, binLabel: '' }
  const tablesChart: ChartSeries =
    counts.monitored_tables > 0
      ? { status: 'value', bins: bins((b) => b.occupied_tables), unit: 'count', provenance: 'api', binLabel: bucketLabel }
      : { status: 'unavailable', bins: [], unit: 'count', provenance: 'api', reason: `No table events for camera ${run.cameraId}.`, binLabel: '' }

  const visitorEvents: VisitorEventSummary = cam
    ? {
        status: 'value',
        cameraId: cam.camera_id,
        entries: cam.entries,
        exits: cam.exits,
        cashierVisitEvents: cam.cashier_visit_events,
        tracksWithCashierVisit: cam.tracks_with_cashier_visit,
        trackLostEvents: cam.track_lost_events,
        gates: cam.gates.map((g) => ({ zoneId: g.zone_id, entries: g.entries, exits: g.exits })),
        unavailable,
      }
    : {
        status: 'unavailable',
        cameraId: run.cameraId,
        entries: 0,
        exits: 0,
        cashierVisitEvents: 0,
        tracksWithCashierVisit: 0,
        trackLostEvents: 0,
        gates: [],
        reason: noVisitors,
        unavailable,
      }

  return {
    entries,
    queueWait,
    occupied,
    timeToClear,
    entriesChart,
    queueChart,
    tablesChart,
    counter: { status: 'unavailable', provenance: 'api', completeJourneys: 0, reachedCounter: 0, incomplete: 0, unknown: 0, reason: 'Journeys are not in the backend yet.' },
    visitorEvents,
    utilization: {
      provenance: 'api',
      entries: tables.tables.map((t) => ({
        tableId: t.table_id,
        pct: t.utilization.occupancy_pct,
        observedMs: t.utilization.reliable_observed_ms,
      })),
    },
    snapshotAsOfMs: snap.asOfMs,
  }
}
