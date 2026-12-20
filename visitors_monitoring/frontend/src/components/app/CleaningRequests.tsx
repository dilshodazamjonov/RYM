import { incidentLabel } from '@/components/app/status'
import type { BoardIncident, StaffStatus } from '@/data/api/staff'
import type { IncidentApiStatus } from '@/data/api/analytics'
import type { IncidentView } from '@/domain/projection'
import { clockLabel, durationLabel, tableName } from '@/domain/format'
import { useSession } from '@/state/session'

/** Manager wording per API incident status (business terms; "Cleared" only for camera verification). */
const API_STATUS_LABEL: Record<IncidentApiStatus, string> = {
  open: 'Needs cleaning',
  resolved: 'Cleared · camera verified',
  review: 'Needs review · guests sat down before clearing',
  dismissed: 'Monitoring disabled · closed without cleaning',
  unconfirmed: 'Needs review · closed without camera confirmation',
}

/** Stage 8B.1 MVP wording per shared-session staff status. */
const STAFF_STATUS_LABEL: Record<StaffStatus, string> = {
  not_open: 'Not open yet',
  open_unassigned: 'Needs cleaning',
  assigned: 'In progress',
  review_requested: 'Needs review · still in use',
  completed: 'Completed',
  repeat_alert: 'Completed · repeat alert for the same visit',
  staff_completed: 'Awaiting verification',
  verification_review: 'Needs review · camera still sees it uncleared',
  resolved: 'Cleared by camera · no staff completion',
  reoccupied: 'Needs review · guests sat down before clearing',
  dismissed: 'Monitoring disabled · closed without cleaning',
  unconfirmed: 'Needs review · closed without a clear table',
}

/** MVP: the operational status of one camera request, from the shared session or this browser. */
function staffOutcome(row: BoardIncident | undefined, local: IncidentView | undefined): { label: string; tone: string; completedAtMs: number | null; by: string | null } | null {
  if (row) {
    const by = row.completion?.actor_id ?? row.assignment?.actor_id ?? null
    const label =
      row.staff_status === 'completed' || row.staff_status === 'assigned'
        ? `${STAFF_STATUS_LABEL[row.staff_status]} · ${by ?? 'unknown'} (unverified name)`
        : STAFF_STATUS_LABEL[row.staff_status]
    const tone = row.staff_status === 'completed' || row.staff_status === 'repeat_alert' || row.staff_status === 'resolved' ? 'text-good' : row.staff_status === 'open_unassigned' ? 'text-check' : row.staff_status === 'assigned' ? 'text-progress' : 'text-unknown'
    return { label, tone, completedAtMs: row.completion?.completed_at_ms ?? null, by: row.completion?.actor_id ?? null }
  }
  if (local) {
    const tone = local.status === 'completed' || local.status === 'repeat' || local.status === 'resolved' ? 'text-good' : local.status === 'open' ? 'text-check' : local.status === 'acknowledged' ? 'text-progress' : 'text-unknown'
    return { label: incidentLabel(local), tone, completedAtMs: local.completedAtMs, by: local.completedBy }
  }
  return null
}

/** Cleaning requests of the run at the Manager's instant, with each request's staff outcome (MVP) or camera status. */
export function CleaningRequests() {
  const { analytics, cameraVerification, staffMode, shared, projection } = useSession()
  const snap = analytics.snapshot
  if (!snap) return null
  const at = clockLabel(snap.asOfMs)
  // MVP (camera verification off): requests show the employees' outcome, never a camera check.
  const mvp = !cameraVerification
  const boardRows = mvp && staffMode === 'shared' && shared.board ? new Map(shared.board.incidents.map((r) => [r.incident.incident_id, r])) : null
  const localRows = mvp && staffMode === 'local' && projection ? new Map(projection.incidents.map((i) => [i.incidentId, i])) : null
  return (
    <section aria-labelledby="requests-title" className="@container flex flex-col gap-2 rounded-2xl border bg-card p-4" data-testid="cleaning-requests">
      <h2 id="requests-title" className="text-[17px] font-bold">
        Cleaning requests
      </h2>
      {snap.incidents.incidents.length === 0 ? (
        <p className="text-sm text-muted-foreground">No cleaning request has opened by {at}.</p>
      ) : (
        <ul className="flex flex-col divide-y" data-testid="request-list">
          {snap.incidents.incidents.map((i) => {
            const outcome = mvp ? staffOutcome(boardRows?.get(i.incident_id), localRows?.get(i.incident_id)) : null
            if (outcome) {
              return (
                <li key={i.incident_id} className="grid gap-1 py-3 @lg:grid-cols-[1fr_auto]">
                  <div>
                    <p className="font-semibold">
                      {tableName(i.table_id)} ·{' '}
                      <span className={outcome.tone} data-testid="request-status" data-status={boardRows?.get(i.incident_id)?.staff_status ?? localRows?.get(i.incident_id)?.status}>
                        {outcome.label}
                      </span>
                    </p>
                    <p className="text-sm text-muted-foreground">
                      Alert at {clockLabel(i.opened_at_ms ?? 0)}
                      {outcome.completedAtMs !== null ? ` · marked cleaned at ${clockLabel(outcome.completedAtMs)}` : ''}
                    </p>
                  </div>
                  <dl className="tnum grid grid-cols-[auto_auto] gap-x-3 text-sm @lg:text-right">
                    {outcome.completedAtMs !== null && i.opened_at_ms !== null ? (
                      <>
                        <dt className="text-muted-foreground">Alert → marked cleaned</dt>
                        <dd className="font-semibold" data-testid="request-alert-to-completion">{durationLabel(outcome.completedAtMs - i.opened_at_ms)}</dd>
                      </>
                    ) : null}
                  </dl>
                </li>
              )
            }
            return (
            <li key={i.incident_id} className="grid gap-1 py-3 @lg:grid-cols-[1fr_auto]">
              <div>
                <p className="font-semibold">
                  {tableName(i.table_id)} ·{' '}
                  <span
                    className={i.status === 'resolved' ? 'text-good' : i.status === 'open' ? 'text-check' : 'text-unknown'}
                    data-testid="request-status"
                    data-status={i.status}
                  >
                    {mvp && i.status === 'resolved' ? 'Cleared by camera · no staff completion' : API_STATUS_LABEL[i.status]}
                  </span>
                </p>
                <p className="text-sm text-muted-foreground">
                  Alert at {clockLabel(i.opened_at_ms ?? 0)}
                  {i.resolved_at_ms !== null ? ` · camera ${mvp ? 'saw it' : 'confirmed'} clear at ${clockLabel(i.resolved_at_ms)}` : ''}
                  {i.status === 'review' && i.ended_at_ms != null ? ` · guests sat down at ${clockLabel(i.ended_at_ms)}` : ''}
                  {i.status === 'dismissed' && i.ended_at_ms != null ? ` · monitoring switched off at ${clockLabel(i.ended_at_ms)}` : ''}
                  {i.status === 'unconfirmed' && i.ended_at_ms != null ? ` · closed at ${clockLabel(i.ended_at_ms)}` : ''}
                </p>
              </div>
              <dl className="tnum grid grid-cols-[auto_auto] gap-x-3 text-sm @lg:text-right">
                {i.status === 'resolved' ? (
                  <>
                    <dt className="text-muted-foreground">Alert → camera confirmation</dt>
                    <dd className="font-semibold">{durationLabel(i.alert_to_resolution_ms ?? 0)}</dd>
                    <dt className="text-muted-foreground">Dirty → camera confirmation</dt>
                    <dd className="font-semibold">{i.dirty_to_resolution_ms === null ? '—' : durationLabel(i.dirty_to_resolution_ms)}</dd>
                  </>
                ) : i.status === 'open' ? (
                  <>
                    <dt className="text-muted-foreground">Since alert</dt>
                    <dd className="font-semibold">{clockLabel(i.elapsed_since_open_ms ?? 0)}</dd>
                  </>
                ) : (
                  <>
                    <dt className="text-muted-foreground">Open for</dt>
                    <dd className="font-semibold">
                      {i.ended_at_ms != null && i.opened_at_ms !== null ? durationLabel(i.ended_at_ms - i.opened_at_ms) : '—'}
                    </dd>
                  </>
                )}
              </dl>
              {i.diagnostic_codes.length > 0 && (
                <p className="text-xs text-muted-foreground @lg:col-span-2" data-testid="request-data-note">
                  Data note in Details.
                </p>
              )}
            </li>
            )
          })}
        </ul>
      )}
    </section>
  )
}
