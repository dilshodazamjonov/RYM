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
}

/** Table inventory stored in run metadata by the table importer (--camera-config). */
export function runInventory(run: ApiRun, cameraId: string): { source: string | null; tables: InventoryTable[] } | null {
  const inv = run.metadata?.camera_inventory
  if (!inv || typeof inv !== 'object') return null
  const cam = (inv as Record<string, unknown>)[cameraId]
  if (!cam || typeof cam !== 'object') return null
  const { source, tables } = cam as { source?: unknown; tables?: unknown }
  if (!Array.isArray(tables)) return null
  const valid = tables.filter(
    (t): t is InventoryTable => typeof t === 'object' && t !== null && typeof (t as InventoryTable).table_id === 'string',
  )
  return { source: typeof source === 'string' ? source : null, tables: valid }
}

/**
 * Geometry is attached only when the run's inventory was created from the very
 * camera config we hold (Otabek's sample_camera_hall.json for camera hall).
 */
function verifiedGeometry(run: ApiRun, cameraId: string): CameraGeometry | null {
  const inv = runInventory(run, cameraId)
  const geometry = contractGeometry()
  return inv?.source === 'sample_camera_hall.json' && geometry.cameraId === cameraId ? geometry : null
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
    return { runId: run.run_id, cameraId, tableId, zone: zoneLabel(inv?.zone ?? null), seats: inv?.seat_count ?? null }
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
