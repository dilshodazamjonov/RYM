import type { TableState } from '@/domain/events'
import type { IncidentStatus, IncidentView, TableView } from '@/domain/projection'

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
      return 'review'
    default:
      return 'good' // completed (waiting for the camera) and resolved
  }
}

export function incidentLabel(incident: IncidentView, me: string | null = null): string {
  const you = (who: string | null) => (who ? `${who}${me && who === me ? ' (you)' : ''}` : 'You')
  if (incident.status === 'resolved') {
    return incident.completedAtMs !== null ? `Cleaned by ${you(incident.completedBy)} · camera verified` : 'Cleared, camera confirmed'
  }
  if (incident.status === 'verify_review') return 'Review: camera still sees it uncleared'
  if (incident.status === 'completed') {
    return incident.verification === 'unavailable'
      ? `Cleaned by ${you(incident.completedBy)} · camera can't verify`
      : `Cleaned by ${you(incident.completedBy)} · waiting for camera`
  }
  if (incident.status === 'review')
    return incident.reviewSource === 'review_needed' ? 'Review: guests sat before clearing' : 'Review: still in use'
  if (incident.status === 'acknowledged') {
    const by = incident.acknowledgedBy
    if (!by) return 'In progress · You'
    return `In progress · ${by}${me && by === me ? ' (you)' : ''}`
  }
  return 'Needs clearing'
}

/** Table tone on the floor map: incident status wins over raw table state. */
export function tableTone(table: TableView | undefined, incident: IncidentView | undefined): Tone {
  if (incident && incident.status !== 'resolved') return incidentTone(incident.status)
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
      return 'Review'
    default:
      return 'Unknown'
  }
}
