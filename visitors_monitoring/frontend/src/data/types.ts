import type { Timeline } from '@/domain/timeline'

/**
 * Where the data on screen comes from. The three kinds are never mixed:
 * - sample:   synthetic, illustrative scenario written for the demo.
 * - contract: Otabek's checked-in JSONL contract sample (real producer format).
 * - api:      read-only events from the local backend API.
 */
export type SourceKind = 'sample' | 'contract' | 'api'

export interface Provenance {
  kind: SourceKind
  /** Short badge text, e.g. "Illustrative data". */
  badge: string
  /** One sentence describing exactly what is shown. */
  detail: string
}

export interface TableMeta {
  runId: string
  cameraId: string
  tableId: string
  zone: string | null
  seats: number | null
  /** Stage 8B: the producer monitors this table for occupancy only (no dirty alerts). */
  occupancyOnly?: boolean
}

export type TableShape = 'square' | 'round'

/** Illustrative floor plan coordinates (sample shift only; never real geometry). */
export interface LayoutTable {
  tableId: string
  x: number
  y: number
  shape: TableShape
  seats: 2 | 4
}

export interface FloorLayout {
  label: string
  width: number
  height: number
  tables: LayoutTable[]
}

export interface Bin {
  label: string
  value: number
}

/** Illustrative manager figures for the sample shift. Never used for other sources. */
export interface IllustrativeShift {
  serviceLabel: string
  confirmedEntries: number
  entriesBins: Bin[]
  queueWaitBinsSec: Bin[]
  meanQueueWaitSec: number
  completedWaits: number
  completeJourneys: number
  reachedCounter: number
  incompleteVisits: number
  unknownVisits: number
  utilizationPct: Record<string, number>
}

/** Normalized camera geometry from a verified camera config (contract sample). */
export interface CameraGeometry {
  clipId: string
  cameraId: string
  width: number
  height: number
  tables: { tableId: string; outline: [number, number][] }[]
}

export interface LoadedRun {
  provenance: Provenance
  runId: string
  cameraId: string
  cameraIds: string[]
  siteLabel: string
  title: string
  durationMs: number
  durationNote: string
  /** Short label when the timeline end is not a verified recording duration. */
  timelineLabel: string | null
  timeline: Timeline
  tables: TableMeta[]
  layout: FloorLayout | null
  focusTableId: string | null
  illustrativeShift: IllustrativeShift | null
  geometry: CameraGeometry | null
}
