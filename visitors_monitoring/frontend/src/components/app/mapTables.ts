import { tableKey } from '@/domain/events'
import { STATE_LABEL } from '@/domain/format'
import { isEnded, type IncidentView, type Projection } from '@/domain/projection'
import type { LoadedRun } from '@/data/types'
import type { MapTable } from './FloorMap'
import { incidentLabel, staffClosedIncident, tableTone, tableToneLabel } from './status'

export function buildMapTables(run: LoadedRun, projection: Projection): MapTable[] {
  const openByTable = new Map<string, IncidentView>()
  for (const i of projection.incidents) if (!isEnded(i.status)) openByTable.set(i.tableId, i)
  return run.tables.map((meta) => {
    const view = projection.tables.get(tableKey(meta.runId, meta.cameraId, meta.tableId))
    const incident = openByTable.get(meta.tableId)
    const closed = incident ? undefined : staffClosedIncident(projection.incidents, view, meta.tableId)
    const tone = tableTone(view, incident, closed)
    const state = view?.state ?? 'unknown'
    // Monitoring disabled: an occupancy-only table (config) or a producer switch-off (runtime).
    const monitoringOff = meta.occupancyOnly === true || (view?.monitoringDisabledAtMs ?? null) !== null
    const base = incident ? incidentLabel(incident) : closed ? 'Marked cleaned' : tableToneLabel(tone, view?.state)
    const label = !incident && monitoringOff ? `${base} · Monitoring disabled` : base
    const a11yLabel = incident ? `${label} (table ${STATE_LABEL[state].toLowerCase()})` : label
    const badge: MapTable['badge'] = incident?.cameraUnavailable
      ? 'camera'
      : incident?.status === 'open' || incident?.status === 'verify_review'
        ? 'alert'
        : incident?.status === 'acknowledged' || incident?.status === 'awaiting_verification'
          ? 'progress'
          : incident?.status === 'review'
            ? 'review'
            : view?.state === 'unknown' && view.sinceMs !== null
              ? 'camera'
              : undefined
    return { tableId: meta.tableId, tone, label, a11yLabel, actionable: incident !== undefined, badge }
  })
}
