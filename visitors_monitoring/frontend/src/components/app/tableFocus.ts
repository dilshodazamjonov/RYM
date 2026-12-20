/**
 * What the table illustration shows at the playhead (Replay and the Staff cleaning demo).
 *
 * Stage 8B.2: a staff completion (MVP) clears the illustrated dishes and reads
 * "Completed · Staff confirmed" until guests sit down again, also after the camera's own later
 * notes (its clear at 119 s in demo1). The camera's observations are never changed: only the
 * drawing follows the staff outcome. An open request highlights the table in amber.
 */
import { tableKey } from '@/domain/events'
import { clockLabel } from '@/domain/format'
import { isEnded, type IncidentView, type TableView } from '@/domain/projection'
import { useSession } from '@/state/session'

export interface FocusState {
  table: TableView | undefined
  incident: IncidentView | undefined
  phase: string
  tone: 'good' | 'check' | 'progress' | 'unknown' | 'free'
  dot: string
  /** Stage 8B.2: the staff completion clears the illustrated dishes (drawing only). */
  staffCleared: boolean
  /** An open request: the table is highlighted in amber. */
  highlight: boolean
}

/**
 * The visit an employee marked cleaned (MVP `completed`, or a repeat alert of that visit) while
 * nobody has sat down since: the camera may still report dirty, unseen or, later, clear.
 */
export function staffConfirmed(incident: IncidentView | undefined, table: TableView | undefined): boolean {
  if (!incident || !table || (incident.status !== 'completed' && incident.status !== 'repeat')) return false
  const doneAt = incident.repeatOf?.completedAtMs ?? incident.completedAtMs
  if (doneAt === null) return false
  if (table.state === 'occupied') return false
  return table.lastOccupiedSinceMs === null || table.lastOccupiedSinceMs <= doneAt
}

export function useTableFocus(): FocusState | null {
  const { run, projection } = useSession()
  if (!run || !projection || !run.focusTableId) return null
  const table = projection.tables.get(tableKey(run.runId, run.cameraId, run.focusTableId))
  const forTable = projection.incidents.filter((i) => i.tableId === run.focusTableId)
  const incident = forTable.find((i) => !isEnded(i.status)) ?? forTable.at(-1)
  const at = projection.atMs
  const base = { table, incident, staffCleared: false, highlight: false }
  if (incident && !isEnded(incident.status)) {
    const since = `${clockLabel(at - incident.openedAtMs)} since alert`
    if (incident.cameraUnavailable) {
      const lost = table?.reason === 'camera_dropout'
      return { ...base, phase: `${lost ? 'Camera view lost' : 'State unknown'} · ${since}`, tone: 'unknown', dot: '#c3ccd0' }
    }
    if (incident.status === 'acknowledged') return { ...base, phase: 'In progress · waiting for “Mark as cleaned”', tone: 'progress', dot: '#c9c2f5' }
    if (incident.status === 'awaiting_verification') return { ...base, phase: 'Awaiting verification · marked cleaned', tone: 'good', dot: '#b2f0cd' }
    if (incident.status === 'verify_review') return { ...base, phase: 'Needs review · camera still sees it uncleared', tone: 'check', dot: '#ffbc75' }
    if (incident.status === 'review') return { ...base, phase: 'Needs review · still in use', tone: 'unknown', dot: '#c3ccd0' }
    return { ...base, phase: `Needs cleaning · ${since}`, tone: 'check', dot: '#ffbc75', highlight: true }
  }
  // MVP: the employee's completion stands through the camera's later notes (e.g. its own clear).
  if (staffConfirmed(incident, table)) {
    return { ...base, phase: 'Completed · Staff confirmed', tone: 'free', dot: '#b2f0cd', staffCleared: true }
  }
  if (incident?.status === 'reoccupied' && table?.state === 'occupied') {
    return { ...base, phase: 'Needs review · guests sat down before clearing', tone: 'unknown', dot: '#c3ccd0' }
  }
  if (incident?.status === 'dismissed' && table?.state === 'clear') {
    return { ...base, phase: 'Monitoring disabled · closed without cleaning', tone: 'free', dot: '#dfe4e6' }
  }
  switch (table?.state) {
    case 'occupied':
      return { ...base, phase: 'Occupied', tone: 'good', dot: '#b2f0cd' }
    case 'dirty':
      return { ...base, phase: 'Vacant · dishes left on the table', tone: 'check', dot: '#ffbc75' }
    case 'clear':
      return incident?.resolvedAtMs != null && incident.status === 'resolved'
        ? { ...base, phase: 'Clear · confirmed by camera', tone: 'good', dot: '#b2f0cd' }
        : { ...base, phase: 'Available', tone: 'free', dot: '#b2f0cd' }
    default:
      // Never observed yet, versus unknown after an observation (only a dropout reason means the view was lost).
      if (!table || table.sinceMs === null) return { ...base, phase: 'Waiting for first observation', tone: 'unknown', dot: '#c3ccd0' }
      return {
        ...base,
        phase: table.reason === 'camera_dropout' ? 'Unknown · camera view lost' : 'Unknown · state not reliable',
        tone: 'unknown',
        dot: '#c3ccd0',
      }
  }
}
