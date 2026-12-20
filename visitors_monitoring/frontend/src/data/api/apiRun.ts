import { isTableEvent, type OperationalEvent } from '@/domain/events'
import { zoneLabel } from '@/domain/format'
import { buildTimeline } from '@/domain/timeline'
import { contractGeometry } from '../contract/contractSample'
import { catalogEntry } from './catalog'
import type { CameraGeometry, LoadedRun, TableMeta } from '../types'
import type { ApiRun } from './client'

interface InventoryTable {
  table_id: string
  zone: string | null
  seat_count: number | null
  excluded: boolean
  /** Stage 8B inventories: monitoring setting and normalised geometry (absent before). */
  monitor_dirty?: boolean
  table_outline?: [number, number][]
}

function isPoint(p: unknown): p is [number, number] {
  return Array.isArray(p) && p.length === 2 && p.every((v) => typeof v === 'number' && v >= 0 && v <= 1)
}

function cameraResolution(inv: { clip_id?: string; resolution?: { width: number; height: number } } | null): {
  media_id: string
  width: number
  height: number
} | null {
  const r = inv?.resolution
  return r && typeof r.width === 'number' && typeof r.height === 'number' ? { media_id: inv?.clip_id ?? 'camera config', width: r.width, height: r.height } : null
}

/** Recording identity stored by the table importer from the producer's manifest (Stage 8B). */
function tableRecording(run: ApiRun, cameraId: string): { media_id: string; width: number; height: number } | null {
  const all = run.metadata?.table_recordings
  if (!all || typeof all !== 'object') return null
  const r = (all as Record<string, unknown>)[cameraId] as Record<string, unknown> | undefined
  if (!r || typeof r.media_id !== 'string' || typeof r.width !== 'number' || typeof r.height !== 'number') return null
  return { media_id: r.media_id, width: r.width, height: r.height }
}

/** Table inventory stored in run metadata by the table importer (--camera-config). */
export function runInventory(
  run: ApiRun,
  cameraId: string,
): { source: string | null; tables: InventoryTable[]; clip_id?: string; resolution?: { width: number; height: number } } | null {
  const inv = run.metadata?.camera_inventory
  if (!inv || typeof inv !== 'object') return null
  const cam = (inv as Record<string, unknown>)[cameraId]
  if (!cam || typeof cam !== 'object') return null
  const { source, tables, clip_id, resolution } = cam as { source?: unknown; tables?: unknown; clip_id?: unknown; resolution?: unknown }
  if (!Array.isArray(tables)) return null
  const res = resolution as { width?: unknown; height?: unknown } | undefined
  const meta = {
    ...(typeof clip_id === 'string' ? { clip_id } : {}),
    ...(res && typeof res.width === 'number' && typeof res.height === 'number' ? { resolution: { width: res.width, height: res.height } } : {}),
  }
  const valid = tables.filter(
    (t): t is InventoryTable => typeof t === 'object' && t !== null && typeof (t as InventoryTable).table_id === 'string',
  )
  return { source: typeof source === 'string' ? source : null, tables: valid, ...meta }
}

/**
 * Geometry is attached only when it is verified for this camera:
 * - the run's inventory was created from the very camera config we hold (Otabek's
 *   sample_camera_hall.json for camera hall), or
 * - Stage 8B: the run's inventory carries the producer's normalised table polygons AND the
 *   run recorded the producer's recording identity with its frame size (manifest), so footage
 *   of another resolution is still refused.
 */
function verifiedGeometry(run: ApiRun, cameraId: string): CameraGeometry | null {
  const inv = runInventory(run, cameraId)
  const geometry = contractGeometry()
  if (inv?.source === 'sample_camera_hall.json' && geometry.cameraId === cameraId) return geometry
  // Frame size: the producer manifest's recording, else the camera config's resolution (the frame
  // the polygons were drawn on). Footage of another size or length is still refused.
  const recording = tableRecording(run, cameraId) ?? cameraResolution(inv)
  const outlined = (inv?.tables ?? []).filter((t) => !t.excluded && Array.isArray(t.table_outline) && t.table_outline.every(isPoint))
  if (!inv || !recording || outlined.length === 0) return null
  return {
    clipId: recording.media_id,
    cameraId,
    width: recording.width,
    height: recording.height,
    tables: outlined.map((t) => ({ tableId: t.table_id, outline: t.table_outline! })),
  }
}

/** Tables the producer monitors for occupancy only (inventory monitor_dirty false). */
export function occupancyOnlyTables(run: ApiRun, cameraId: string): string[] {
  return (runInventory(run, cameraId)?.tables ?? []).filter((t) => t.monitor_dirty === false).map((t) => t.table_id)
}

export function camerasIn(events: readonly OperationalEvent[]): string[] {
  return [...new Set(events.map((e) => e.camera_id))].sort()
}

/** Pick a camera with table events first (the cleaning demo), else the first camera. */
export function defaultCamera(events: readonly OperationalEvent[]): string | null {
  const withTables = events.find(isTableEvent)
  return withTables?.camera_id ?? camerasIn(events)[0] ?? null
}

/**
 * Build the view model for one run and ONE camera. Cameras are never merged:
 * G420 and G421, for example, stay separate selections.
 */
export function loadApiRun(run: ApiRun, allEvents: readonly OperationalEvent[], cameraId: string): LoadedRun {
  const events = allEvents.filter((e) => e.camera_id === cameraId)
  const timeline = buildTimeline(events)
  const inventory = runInventory(run, cameraId)
  const observed = events.filter(isTableEvent).map((e) => e.table_id)
  const listed = (inventory?.tables ?? []).filter((t) => !t.excluded).map((t) => t.table_id)
  const tableIds = [...new Set([...listed, ...observed])].sort()
  const tables: TableMeta[] = tableIds.map((tableId) => {
    const inv = inventory?.tables.find((t) => t.table_id === tableId)
    return {
      runId: run.run_id,
      cameraId,
      tableId,
      zone: zoneLabel(inv?.zone ?? null),
      seats: inv?.seat_count ?? null,
      occupancyOnly: inv?.monitor_dirty === false,
    }
  })
  const lastTs = timeline.events.at(-1)?.ts_ms ?? 0
  // No verified duration: use the decoder-verified processed coverage when the catalog
  // documents one, otherwise end at the latest stored event. Both are labelled.
  const coverageEnd = catalogEntry(run.run_id)?.verifiedCoverageEndMs ?? null
  const useCoverage = run.duration_ms === null && coverageEnd !== null && coverageEnd >= lastTs
  const durationMs = run.duration_ms ?? (useCoverage ? coverageEnd : lastTs)
  const firstIncident = timeline.events.find((e) => e.type === 'cleaning_opened')
  return {
    provenance: {
      kind: 'api',
      badge: 'Recorded via API',
      detail: catalogEntry(run.run_id)?.description ?? `Recorded events from the local API, camera ${cameraId}.`,
    },
    runId: run.run_id,
    cameraId,
    cameraIds: camerasIn(allEvents),
    siteLabel: `Camera ${cameraId}`,
    title: `Run ${run.run_id}`,
    durationMs,
    timelineLabel: run.duration_ms !== null ? null : useCoverage ? 'Processed coverage' : 'Ends at latest event',
    durationNote:
      run.duration_ms !== null
        ? 'Recorded run duration'
        : useCoverage
          ? `Processed coverage from the decoder report (${catalogEntry(run.run_id)?.coverageEvidence ?? ''})`
          : 'Latest-event timeline: the run has no recorded duration',
    timeline,
    tables,
    layout: null,
    focusTableId: firstIncident && 'table_id' in firstIncident ? firstIncident.table_id : (tableIds[0] ?? null),
    illustrativeShift: null,
    geometry: verifiedGeometry(run, cameraId),
  }
}
