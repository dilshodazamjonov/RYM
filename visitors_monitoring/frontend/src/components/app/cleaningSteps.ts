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
 * MVP (camera verification off, Stage 8B.1): five steps, Occupied → Needs cleaning → Alert
 * (camera) → In progress → Completed (staff). The employee's completion is the last step.
 *
 * With camera verification on, the six steps of one cleaning task, each from its own source:
 * Occupied → Needs cleaning → Alert (camera) → Assigned → Staff completed (staff) → Camera verified.
 * Staff completion and camera verification are separate steps and never merged; only the
 * camera's sustained clear surface completes the last step (never a monitoring switch-off).
 */
export function cleaningSteps(incident: IncidentView, atMs: number, me: string | null = null): Step[] {
  const at = (ms: number | null) => (ms === null ? null : clockLabel(ms))
  const mvp = !incident.cameraVerification
  const steps: Step[] = [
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
      detail: (at(incident.dirtySinceMs) ?? 'Start not observed') + (incident.departureMs !== null ? ` · guests left ${clockLabel(incident.departureMs)}` : ''),
      state: incident.dirtySinceMs === null ? 'muted' : 'done',
      source: 'Camera',
    },
    { key: 'alert', label: 'Alert', detail: clockLabel(incident.openedAtMs), state: 'done', source: 'Camera' },
    {
      key: 'assigned',
      label: 'Assigned',
      detail:
        incident.status === 'repeat'
          ? 'Not needed · repeat alert for the same visit'
          : incident.acknowledgedAtMs === null
          ? incident.endedAtMs !== null
            ? 'Nobody took it'
            : 'Waiting for someone to take it'
          : `${clockLabel(incident.acknowledgedAtMs)} · ${who(incident.acknowledgedBy, me)}`,
      state: incident.acknowledgedAtMs !== null ? 'done' : incident.endedAtMs !== null || incident.status === 'repeat' ? 'muted' : 'current',
      source: 'Staff',
    },
    {
      key: 'completed',
      label: mvp ? 'Completed' : 'Staff completed',
      detail:
        incident.status === 'repeat' && incident.repeatOf
          ? `Already marked cleaned ${clockLabel(incident.repeatOf.completedAtMs)} · ${who(incident.repeatOf.completedBy, me)}`
          : incident.completedAtMs !== null
          ? `${clockLabel(incident.completedAtMs)} · ${who(incident.completedBy, me)}`
          : incident.resolvedAtMs !== null
            ? mvp
              ? 'Not marked (the camera saw it clear first)'
              : 'Not marked (camera closed it first)'
            : incident.endedAtMs !== null
              ? 'Not marked (the request ended)'
              : 'Not marked yet',
      state:
        incident.completedAtMs !== null || incident.status === 'repeat'
          ? 'done'
          : incident.endedAtMs !== null
            ? 'muted'
            : incident.acknowledgedAtMs !== null
              ? 'current'
              : 'pending',
      source: 'Staff',
    },
  ]
  return mvp ? steps : [...steps, verifiedStep(incident, atMs)]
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
    case 'monitoring_disabled':
      return {
        ...base,
        detail: `Not verified · dirty monitoring switched off at ${clockLabel(incident.dismissedAtMs ?? atMs)}${incident.completedAtMs !== null ? '; manual completion kept' : ''}`,
        state: 'muted',
      }
    case 'not_confirmed':
      return {
        ...base,
        detail: `Not verified · closed at ${clockLabel(incident.unconfirmedAtMs ?? atMs)} without a confirmed clear surface${incident.completedAtMs !== null ? '; manual completion kept' : ''}`,
        state: 'warn',
      }
    case 'reoccupied':
      return {
        ...base,
        detail: `Not verified · guests sat down at ${clockLabel(incident.endedAtMs ?? atMs)} before clearing${incident.completedAtMs !== null ? '; manual completion kept' : ''}`,
        state: 'warn',
      }
    default:
      return { ...base, detail: 'Waiting for a clear surface', state: 'pending' }
  }
}
