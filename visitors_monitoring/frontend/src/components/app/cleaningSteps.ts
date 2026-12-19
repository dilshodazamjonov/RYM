import { clockLabel } from '@/domain/format'
import type { IncidentView } from '@/domain/projection'

export type StepState = 'done' | 'current' | 'pending' | 'warn' | 'muted'

export interface Step {
  key: 'occupied' | 'dirty' | 'alert' | 'assigned' | 'completed' | 'verified'
  label: string
  detail: string
  state: StepState
  source: 'Camera' | 'Staff'
}

const who = (actor: string | null, me: string | null) => (actor ? `${actor}${me && actor === me ? ' (you)' : ''}` : 'this browser')

/**
 * The six steps of one cleaning task, each from its own source:
 * Occupied → Needs cleaning → Alert (camera) → Assigned → Staff completed (staff) → Camera verified.
 * Staff completion and camera verification are separate steps and never merged.
 */
export function cleaningSteps(incident: IncidentView, atMs: number, me: string | null = null): Step[] {
  const at = (ms: number | null) => (ms === null ? null : clockLabel(ms))
  return [
    {
      key: 'occupied',
      label: 'Occupied',
      detail: at(incident.occupiedSinceMs) ?? 'Not observed',
      state: incident.occupiedSinceMs === null ? 'muted' : 'done',
      source: 'Camera',
    },
    {
      key: 'dirty',
      label: 'Needs cleaning',
      detail: at(incident.dirtySinceMs) ?? 'Start not observed',
      state: incident.dirtySinceMs === null ? 'muted' : 'done',
      source: 'Camera',
    },
    { key: 'alert', label: 'Alert', detail: clockLabel(incident.openedAtMs), state: 'done', source: 'Camera' },
    {
      key: 'assigned',
      label: 'Assigned',
      detail:
        incident.acknowledgedAtMs === null
          ? incident.resolvedAtMs !== null
            ? 'Nobody took it'
            : 'Waiting for someone to take it'
          : `${clockLabel(incident.acknowledgedAtMs)} · ${who(incident.acknowledgedBy, me)}`,
      state: incident.acknowledgedAtMs !== null ? 'done' : incident.resolvedAtMs !== null ? 'muted' : 'current',
      source: 'Staff',
    },
    {
      key: 'completed',
      label: 'Staff completed',
      detail:
        incident.completedAtMs !== null
          ? `${clockLabel(incident.completedAtMs)} · ${who(incident.completedBy, me)}`
          : incident.resolvedAtMs !== null
            ? 'Not marked (camera closed it first)'
            : 'Not marked yet',
      state:
        incident.completedAtMs !== null ? 'done' : incident.resolvedAtMs !== null ? 'muted' : incident.acknowledgedAtMs !== null ? 'current' : 'pending',
      source: 'Staff',
    },
    verifiedStep(incident, atMs),
  ]
}

function verifiedStep(incident: IncidentView, atMs: number): Step {
  const base = { key: 'verified' as const, label: 'Camera verified', source: 'Camera' as const }
  switch (incident.verification) {
    case 'verified':
      return { ...base, detail: `${clockLabel(incident.resolvedAtMs ?? atMs)}${incident.reviewSinceMs !== null ? ' · after the grace period' : ''}`, state: 'done' }
    case 'camera_only':
      return { ...base, detail: `${clockLabel(incident.resolvedAtMs ?? atMs)} · no staff completion`, state: 'done' }
    case 'pending':
      return { ...base, detail: `Waiting · review at ${clockLabel(incident.verificationDueAtMs ?? atMs)} if still uncleared`, state: 'current' }
    case 'review_required':
      return { ...base, detail: `Still uncleared at ${clockLabel(incident.reviewSinceMs ?? atMs)} · review requested`, state: 'warn' }
    case 'unavailable':
      return { ...base, detail: 'Unavailable · the camera cannot see this table; manual completion kept', state: 'warn' }
    default:
      return { ...base, detail: 'Waiting for a clear surface', state: 'pending' }
  }
}
