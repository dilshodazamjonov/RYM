import type { TableState } from '@/domain/events'
import { clockLabel } from '@/domain/format'
import { isEnded, type IncidentStatus, type IncidentView, type TableView } from '@/domain/projection'

/** Visual tone of a table or task. Colour is always paired with a label. */
export type Tone = 'check' | 'progress' | 'good' | 'free' | 'unknown' | 'review'

export const TONE_CLASSES: Record<Tone, { text: string; soft: string; fill: string; edge: string }> = {
  check: { text: 'text-check', soft: 'bg-check-soft', fill: 'bg-check-fill', edge: 'border-check-edge' },
  progress: { text: 'text-progress', soft: 'bg-progress-soft', fill: 'bg-progress-fill', edge: 'border-progress-edge' },
  good: { text: 'text-good', soft: 'bg-good-soft', fill: 'bg-good-fill', edge: 'border-good-edge' },
  free: { text: 'text-muted-foreground', soft: 'bg-card', fill: 'bg-card', edge: 'border-unknown-edge/60' },
  unknown: { text: 'text-unknown', soft: 'bg-unknown-soft', fill: 'bg-unknown-soft', edge: 'border-unknown-edge' },
  review: { text: 'text-unknown', soft: 'bg-unknown-soft', fill: 'bg-unknown-soft', edge: 'border-unknown-edge' },
}

/** SVG colours for the floor map: [fill, edge, ink]. */
export const TONE_SVG: Record<Tone, [string, string, string]> = {
  check: ['#ffdaaa', '#d86b19', '#8f3706'],
  progress: ['#e1defb', '#8076ba', '#493d8f'],
  good: ['#d1e9df', '#408671', '#124f41'],
  free: ['#ffffff', '#adbbb6', '#4f625d'],
  unknown: ['#e3e8eb', '#7c898d', '#3d5963'],
  review: ['#e3e8eb', '#7c898d', '#3d5963'],
}

export function incidentTone(status: IncidentStatus): Tone {
  switch (status) {
    case 'open':
    case 'verify_review':
      return 'check'
    case 'acknowledged':
      return 'progress'
    case 'review':
    case 'reoccupied':
    case 'unconfirmed':
      return 'review'
    case 'dismissed':
      return 'unknown'
    default:
      return 'good' // completed, awaiting verification and cleared
  }
}

/**
 * The business term for a cleaning task. MVP (Stage 8B.1): Needs cleaning · In progress ·
 * Completed · Needs review, plus Monitoring disabled and Cleared (the camera confirmed a clear
 * table before any employee completion). "Awaiting verification" exists only with camera
 * verification on.
 */
export type StatusTerm =
  | 'Needs cleaning'
  | 'In progress'
  | 'Completed'
  | 'Awaiting verification'
  | 'Cleared'
  | 'Needs review'
  | 'Monitoring disabled'

export function statusTerm(status: IncidentStatus): StatusTerm {
  switch (status) {
    case 'open':
      return 'Needs cleaning'
    case 'acknowledged':
      return 'In progress'
    case 'completed':
    case 'repeat':
      return 'Completed'
    case 'awaiting_verification':
      return 'Awaiting verification'
    case 'resolved':
      return 'Cleared'
    case 'dismissed':
      return 'Monitoring disabled'
    default:
      return 'Needs review' // still in use, camera still sees it uncleared, reoccupied before clearing
  }
}

export function incidentLabel(incident: IncidentView, me: string | null = null): string {
  const you = (who: string | null) => (who ? `${who}${me && who === me ? ' (you)' : ''}` : 'You')
  switch (incident.status) {
    case 'completed':
      return `Completed · marked cleaned by ${you(incident.completedBy)} at ${clockLabel(incident.completedAtMs ?? 0)}`
    case 'repeat':
      return `Completed · repeat alert, already marked cleaned${incident.repeatOf?.completedBy ? ` by ${you(incident.repeatOf.completedBy)}` : ''}`
    case 'resolved':
      return incident.completedAtMs !== null
        ? `Cleared · cleaned by ${you(incident.completedBy)}, camera verified`
        : 'Cleared by camera · before anyone marked it'
    case 'dismissed':
      return 'Monitoring disabled · closed without cleaning'
    case 'reoccupied':
      return 'Needs review · guests sat down before clearing'
    case 'unconfirmed':
      return 'Needs review · closed without camera confirmation'
    case 'verify_review':
      return 'Needs review · camera still sees it uncleared'
    case 'awaiting_verification':
      return incident.verification === 'unavailable'
        ? `Awaiting verification · cleaned by ${you(incident.completedBy)}, camera can't see the table`
        : `Awaiting verification · cleaned by ${you(incident.completedBy)}`
    case 'review':
      return 'Needs review · still in use'
    case 'acknowledged': {
      const by = incident.acknowledgedBy
      if (!by) return 'In progress · You'
      return `In progress · ${by}${me && by === me ? ' (you)' : ''}`
    }
    default:
      return 'Needs cleaning'
  }
}

/**
 * MVP: the latest task on a table closed by an employee ("Mark as cleaned" or a repeat alert of
 * that visit) while the camera still reports the same dirty episode (or cannot see the table).
 * Undefined once guests sat down again after the completion: that is a new visit.
 */
export function staffClosedIncident(incidents: readonly IncidentView[], table: TableView | undefined, tableId: string): IncidentView | undefined {
  const done = incidents.filter((i) => i.tableId === tableId && (i.status === 'completed' || i.status === 'repeat')).at(-1)
  if (!done || !table || (table.state !== 'dirty' && table.state !== 'unknown')) return undefined
  const closedAt = done.repeatOf?.completedAtMs ?? done.completedAtMs
  if (closedAt === null) return undefined
  if (table.lastOccupiedSinceMs !== null && table.lastOccupiedSinceMs > closedAt) return undefined
  if (incidents.some((i) => i.tableId === tableId && !isEnded(i.status))) return undefined
  return done
}

/** Table tone on the floor map: incident status wins over raw table state. */
export function tableTone(table: TableView | undefined, incident: IncidentView | undefined, staffClosed?: IncidentView): Tone {
  if (incident && !isEnded(incident.status)) return incidentTone(incident.status)
  if (staffClosed) return 'free' // marked cleaned; the camera's dirty episode is not a new request
  const state: TableState = table?.state ?? 'unknown'
  if (state === 'occupied') return 'good'
  if (state === 'clear') return 'free'
  if (state === 'dirty') return 'check'
  return 'unknown'
}

export function tableToneLabel(tone: Tone, state: TableState | undefined): string {
  switch (tone) {
    case 'check':
      return state === 'dirty' ? 'Vacant, not cleared' : 'Check table'
    case 'progress':
      return 'In progress'
    case 'good':
      return 'Occupied'
    case 'free':
      return 'Available'
    case 'review':
      return 'Needs review'
    default:
      return 'Unknown'
  }
}
