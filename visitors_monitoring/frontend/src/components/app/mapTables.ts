import { tableKey } from '@/domain/events'
import { STATE_LABEL } from '@/domain/format'
import type { IncidentView, Projection } from '@/domain/projection'
import type { LoadedRun } from '@/data/types'
import type { MapTable } from './FloorMap'
import { incidentLabel, tableTone, tableToneLabel } from './status'

export function buildMapTables(run: LoadedRun, projection: Projection): MapTable[] {
  const openByTable = new Map<string, IncidentView>()
  for (const i of projection.incidents) if (i.status !== 'resolved') openByTable.set(i.tableId, i)
  return run.tables.map((meta) => {
    const view = projection.tables.get(tableKey(meta.runId, meta.cameraId, meta.tableId))
    const incident = openByTable.get(meta.tableId)
    const tone = tableTone(view, incident)
    const state = view?.state ?? 'unknown'
    const label = incident ? incidentLabel(incident) : tableToneLabel(tone, view?.state)
    const a11yLabel = incident ? `${label} (table ${STATE_LABEL[state].toLowerCase()})` : label
    const badge: MapTable['badge'] = incident?.cameraUnavailable
      ? 'camera'
      : incident?.status === 'open' || incident?.status === 'verify_review'
        ? 'alert'
        : incident?.status === 'acknowledged' || incident?.status === 'completed'
          ? 'progress'
          : incident?.status === 'review'
            ? 'review'
            : view?.state === 'unknown' && view.sinceMs !== null
              ? 'camera'
              : undefined
    return { tableId: meta.tableId, tone, label, a11yLabel, actionable: incident !== undefined, badge }
  })
}
