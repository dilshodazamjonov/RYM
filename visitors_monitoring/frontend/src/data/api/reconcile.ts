import type { Projection } from '@/domain/projection'
import type { AnalyticsSnapshot } from './analytics'

export interface Reconciliation {
  status: 'match' | 'mismatch' | 'pending'
  asOfMs: number | null
  problems: string[]
}

/**
 * Compares the local event replay with the backend snapshot at the same instant:
 * active incidents (and their alert age) and every table's state.
 */
export function reconcile(projection: Projection | null, snap: AnalyticsSnapshot | null): Reconciliation {
  if (!projection || !snap) return { status: 'pending', asOfMs: snap?.asOfMs ?? null, problems: [] }
  if (snap.asOfMs !== projection.atMs) return { status: 'pending', asOfMs: snap.asOfMs, problems: [] }
  const problems: string[] = []
  // Camera facts only: the API's analytics never include staff actions, so a task an employee
  // closed (Stage 8B.1) is compared by its camera state (no camera outcome yet = active).
  const localActive = projection.incidents.filter((i) => i.endedAtMs === null)
  const apiActive = snap.incidents.incidents.filter((i) => i.active)
  if (localActive.length !== apiActive.length) {
    problems.push(`active incidents: replay ${localActive.length}, API ${apiActive.length}`)
  }
  for (const inc of localActive) {
    const api = apiActive.find((a) => a.incident_id === inc.incidentId && a.camera_id === inc.cameraId)
    if (!api) problems.push(`incident ${inc.incidentId} active locally only`)
    else if (api.elapsed_since_open_ms !== projection.atMs - inc.openedAtMs) {
      problems.push(`incident ${inc.incidentId}: alert age ${projection.atMs - inc.openedAtMs} ms vs API ${api.elapsed_since_open_ms} ms`)
    }
  }
  for (const t of snap.tables.tables) {
    const local = [...projection.tables.values()].find((v) => v.tableId === t.table_id && v.cameraId === t.camera_id)
    const state = local?.state ?? 'unknown'
    if (state !== t.current_state) problems.push(`table ${t.table_id}: replay ${state}, API ${t.current_state}`)
  }
  return { status: problems.length ? 'mismatch' : 'match', asOfMs: snap.asOfMs, problems }
}
