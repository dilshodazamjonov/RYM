/**
 * ILLUSTRATIVE sample shift: a 12-table demo café floor and manager figures.
 * These values are hand-written for the demo and are labelled as such in the UI.
 * They are only ever used when the "Sample shift" data source is selected.
 */
import { parseEvent } from '@/domain/parse'
import { buildTimeline } from '@/domain/timeline'
import type { FloorLayout, IllustrativeShift, LoadedRun, TableMeta } from '../types'
import {
  SAMPLE_CAMERA_ID,
  SAMPLE_DURATION_MS,
  SAMPLE_FOCUS_TABLE,
  SAMPLE_RUN_ID,
  syntheticScenarioRecords,
} from './syntheticScenario'

const ZONES: Record<string, string> = {
  T01: 'Window row',
  T02: 'Window row',
  T03: 'Window row',
  T04: 'Window row',
  T05: 'Center aisle',
  T06: 'Center aisle',
  T07: 'Center aisle',
  T08: 'Center aisle',
  T09: 'Near entrance',
  T10: 'Near entrance',
  T11: 'Garden side',
  T12: 'Garden side',
}

const ROUND = new Set(['T02', 'T03', 'T09', 'T12'])

export const SAMPLE_LAYOUT: FloorLayout = {
  label: 'Illustrative floor plan',
  width: 758,
  height: 460,
  tables: Array.from({ length: 12 }, (_, i) => {
    const tableId = `T${String(i + 1).padStart(2, '0')}`
    const round = ROUND.has(tableId)
    return {
      tableId,
      x: 205 + (i % 4) * 142,
      y: 98 + Math.floor(i / 4) * 139,
      shape: round ? ('round' as const) : ('square' as const),
      seats: round ? (2 as const) : (4 as const),
    }
  }),
}

const HALF_HOURS = ['11:00', '11:30', '12:00', '12:30', '13:00', '13:30', '14:00', '14:30']

export const SAMPLE_SHIFT: IllustrativeShift = {
  serviceLabel: 'Lunch service, 11:00–15:00',
  confirmedEntries: 126,
  entriesBins: [7, 11, 16, 23, 26, 20, 14, 9].map((value, i) => ({ label: HALF_HOURS[i]!, value })),
  queueWaitBinsSec: [52, 80, 108, 153, 221, 181, 132, 94].map((value, i) => ({ label: HALF_HOURS[i]!, value })),
  meanQueueWaitSec: 134,
  completedWaits: 78,
  completeJourneys: 94,
  reachedCounter: 78,
  incompleteVisits: 24,
  unknownVisits: 8,
  utilizationPct: {
    T01: 84, T02: 59, T03: 78, T04: 91, T05: 68, T06: 74,
    T07: 63, T08: 53, T09: 18, T10: 65, T11: 62, T12: 38,
  },
}

export function loadSampleRun(): LoadedRun {
  const events = syntheticScenarioRecords().map((record, i) => parseEvent(record, `sample-scenario:${i + 1}`))
  const tables: TableMeta[] = SAMPLE_LAYOUT.tables.map((t) => ({
    runId: SAMPLE_RUN_ID,
    cameraId: SAMPLE_CAMERA_ID,
    tableId: t.tableId,
    zone: ZONES[t.tableId] ?? null,
    seats: t.seats,
  }))
  return {
    provenance: {
      kind: 'sample',
      badge: 'Illustrative data',
      detail: 'Synthetic 60-second scenario and illustrative shift figures written for this sample. No camera is connected.',
    },
    runId: SAMPLE_RUN_ID,
    cameraId: SAMPLE_CAMERA_ID,
    cameraIds: [SAMPLE_CAMERA_ID],
    siteLabel: 'Sample café',
    title: 'Sample shift',
    durationMs: SAMPLE_DURATION_MS,
    durationNote: 'Synthetic scenario length',
    timelineLabel: null,
    timeline: buildTimeline(events),
    tables,
    layout: SAMPLE_LAYOUT,
    focusTableId: SAMPLE_FOCUS_TABLE,
    illustrativeShift: SAMPLE_SHIFT,
    geometry: null,
  }
}
