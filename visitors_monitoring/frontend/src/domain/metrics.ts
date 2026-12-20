/**
 * Manager metrics. Illustrative figures are used only for the sample shift.
 * For contract/API data every number is derived from events up to the playhead;
 * when no trustworthy source exists the metric is "unavailable" (never zero).
 */
import type { Bin, LoadedRun } from '@/data/types'
import { isVisitorEvent, type VisitorEvent } from './events'
import { durationLabel } from './format'
import { isEnded, type Projection } from './projection'
import { countAtOrBefore } from './timeline'

export type Provenance = 'illustrative' | 'events' | 'api'

export type Metric =
  | { status: 'value'; value: string; caption: string; provenance: Provenance }
  | { status: 'empty'; value: string; caption: string; provenance: Provenance }
  | { status: 'unavailable'; reason: string }

export interface ChartSeries {
  status: 'value' | 'unavailable'
  bins: Bin[]
  unit: 'count' | 'seconds'
  provenance: Provenance
  reason?: string
  binLabel: string
}

export interface CounterSummary {
  status: 'value' | 'unavailable'
  provenance: Provenance
  completeJourneys: number
  reachedCounter: number
  incomplete: number
  unknown: number
  reason?: string
}

/** Raw visitor event totals for ONE camera (API). Events, not people. */
export interface VisitorEventSummary {
  status: 'value' | 'unavailable'
  cameraId: string
  entries: number
  exits: number
  cashierVisitEvents: number
  tracksWithCashierVisit: number
  trackLostEvents: number
  gates: { zoneId: string; entries: number; exits: number }[]
  reason?: string
  unavailable: { metric: string; reason: string }[]
}

export interface UtilizationEntry {
  tableId: string
  pct: number | null
  observedMs: number
}

export interface ManagerMetrics {
  entries: Metric
  queueWait: Metric
  occupied: Metric
  timeToClear: Metric
  entriesChart: ChartSeries
  queueChart: ChartSeries
  counter: CounterSummary
  utilization: { provenance: Provenance; entries: UtilizationEntry[] }
  /** API mode only. */
  tablesChart?: ChartSeries
  visitorEvents?: VisitorEventSummary
  /** Playhead of the backend snapshot behind these numbers (API mode). */
  snapshotAsOfMs?: number | null
}

function visitorEventsUpTo(run: LoadedRun, atMs: number): { any: boolean; events: VisitorEvent[] } {
  const all = run.timeline.events
  const any = all.some(isVisitorEvent)
  const applied = all.slice(0, countAtOrBefore(all, atMs)).filter(isVisitorEvent)
  return { any, events: applied }
}

const NO_VISITOR_EVENTS = (camera: string) =>
  `No visitor-pipeline events for camera ${camera} in this run. Entries are never inferred from raw detections.`

export function computeManagerMetrics(run: LoadedRun, projection: Projection): ManagerMetrics {
  const shift = run.illustrativeShift
  const visitors = visitorEventsUpTo(run, projection.atMs)

  // Tables: always from the event projection, so staff and manager agree.
  const tables = [...projection.tables.values()]
  const occupiedNow = tables.filter((t) => t.state === 'occupied').length
  const unknownNow = tables.filter((t) => t.state === 'unknown').length
  const awaiting = projection.incidents.filter((i) => !isEnded(i.status)).length
  const occupied: Metric =
    tables.length === 0
      ? { status: 'unavailable', reason: 'No table events or table list for this camera.' }
      : {
          status: 'value',
          value: `${occupiedNow} / ${tables.length}`,
          caption: `${awaiting} ${awaiting === 1 ? 'table' : 'tables'} awaiting checks${unknownNow ? ` · ${unknownNow} unknown` : ''}`,
          provenance: 'events',
        }

  // Stage 8B.1 MVP: an employee's "Mark as cleaned" closes the task, so the time to clear is the
  // alert to that press. With camera verification on it stays the alert to the camera's confirmation.
  const staffConfirmed = projection.incidents.some((i) => !i.cameraVerification)
  const completed = projection.incidents.filter((i) => i.status === 'completed' && i.completedAtMs !== null)
  const resolved = projection.incidents.filter((i) => i.resolvedAtMs !== null)
  const timeToClear: Metric = staffConfirmed
    ? completed.length === 0
      ? { status: 'empty', value: '—', caption: 'No task marked cleaned yet in this run', provenance: 'events' }
      : {
          status: 'value',
          value: durationLabel(completed.reduce((sum, i) => sum + ((i.completedAtMs ?? 0) - i.openedAtMs), 0) / completed.length),
          caption: `${completed.length} ${completed.length === 1 ? 'task' : 'tasks'} marked cleaned by staff, alert to completion`,
          provenance: 'events',
        }
    : resolved.length === 0
      ? {
          status: 'empty',
          value: '—',
          caption: 'No clearing completed yet in this run',
          provenance: 'events',
        }
      : {
          status: 'value',
          value: durationLabel(
            resolved.reduce((sum, i) => sum + ((i.resolvedAtMs ?? 0) - i.openedAtMs), 0) / resolved.length,
          ),
          caption: `${resolved.length} completed ${resolved.length === 1 ? 'clearing' : 'clearings'}, alert to confirmed clear`,
          provenance: 'events',
        }

  let entries: Metric
  let queueWait: Metric
  let entriesChart: ChartSeries
  let queueChart: ChartSeries
  let counter: CounterSummary

  if (shift) {
    entries = { status: 'value', value: String(shift.confirmedEntries), caption: 'Across monitored doors', provenance: 'illustrative' }
    queueWait = {
      status: 'value',
      value: durationLabel(shift.meanQueueWaitSec * 1000),
      caption: `${shift.completedWaits} completed waits`,
      provenance: 'illustrative',
    }
    entriesChart = { status: 'value', bins: shift.entriesBins, unit: 'count', provenance: 'illustrative', binLabel: '30 minutes' }
    queueChart = { status: 'value', bins: shift.queueWaitBinsSec, unit: 'seconds', provenance: 'illustrative', binLabel: '30 minutes' }
    counter = {
      status: 'value',
      provenance: 'illustrative',
      completeJourneys: shift.completeJourneys,
      reachedCounter: shift.reachedCounter,
      incomplete: shift.incompleteVisits,
      unknown: shift.unknownVisits,
    }
  } else {
    const queueReason = 'Event schema 1.0 has no queue events yet, so queue wait is not inferred.'
    queueWait = { status: 'unavailable', reason: queueReason }
    queueChart = { status: 'unavailable', bins: [], unit: 'seconds', provenance: 'events', reason: queueReason, binLabel: '' }
    if (!visitors.any) {
      const reason = NO_VISITOR_EVENTS(run.cameraId)
      entries = { status: 'unavailable', reason }
      entriesChart = { status: 'unavailable', bins: [], unit: 'count', provenance: 'events', reason, binLabel: '' }
      counter = { status: 'unavailable', provenance: 'events', completeJourneys: 0, reachedCounter: 0, incomplete: 0, unknown: 0, reason }
    } else {
      const entered = visitors.events.filter((e) => e.type === 'entered')
      entries = {
        status: 'value',
        value: String(entered.length),
        caption: `Line crossings on camera ${run.cameraId}`,
        provenance: 'events',
      }
      const binCount = 8
      const binMs = Math.max(1000, Math.ceil(run.durationMs / binCount / 1000) * 1000)
      const bins: Bin[] = Array.from({ length: binCount }, (_, i) => ({
        label: durationLabel(i * binMs),
        value: entered.filter((e) => e.ts_ms >= i * binMs && e.ts_ms < (i + 1) * binMs).length,
      }))
      entriesChart = { status: 'value', bins, unit: 'count', provenance: 'events', binLabel: durationLabel(binMs) }
      counter = summarizeVisits(visitors.events)
    }
  }

  const utilization = shift
    ? {
        provenance: 'illustrative' as const,
        entries: run.tables.map((t) => ({ tableId: t.tableId, pct: shift.utilizationPct[t.tableId] ?? null, observedMs: 0 })),
      }
    : {
        provenance: 'events' as const,
        entries: tables.map((t) => ({
          tableId: t.tableId,
          pct: t.observedMs > 0 ? Math.round((100 * t.occupiedMs) / t.observedMs) : null,
          observedMs: t.observedMs,
        })),
      }

  return { entries, queueWait, occupied, timeToClear, entriesChart, queueChart, counter, utilization }
}

/**
 * Complete visit = a track with `entered` and `exited` and no `track_lost`.
 * Counter interaction is reported only for complete visits. A lost track is
 * incomplete, never a departure; no counter visit is not a lost sale.
 */
export function summarizeVisits(events: readonly VisitorEvent[]): CounterSummary {
  const byTrack = new Map<string, Set<string>>()
  for (const e of events) {
    const set = byTrack.get(e.track_id) ?? new Set<string>()
    set.add(e.type)
    byTrack.set(e.track_id, set)
  }
  let complete = 0
  let counter = 0
  let incomplete = 0
  let unknown = 0
  for (const types of byTrack.values()) {
    if (types.has('track_lost')) incomplete += 1
    else if (types.has('entered') && types.has('exited')) {
      complete += 1
      if (types.has('cashier_visited')) counter += 1
    } else if (types.has('entered')) incomplete += 1
    else unknown += 1
  }
  return { status: 'value', provenance: 'events', completeJourneys: complete, reachedCounter: counter, incomplete, unknown }
}
