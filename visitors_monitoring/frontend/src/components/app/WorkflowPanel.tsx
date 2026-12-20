import { Armchair, BellRing, CheckCheck, EyeOff, Hand, RefreshCw, ScanEye, Timer, TriangleAlert, Users } from 'lucide-react'
import { clockLabel, durationLabel } from '@/domain/format'
import type { Stats, WorkflowFigures } from '@/domain/workflow'
import { useWorkflowFigures } from './useWorkflowFigures'
import { StatCard } from './StatCard'

function median(s: Stats): string {
  return s.medianMs === null ? '—' : durationLabel(s.medianMs)
}

function sample(s: Stats, what: string): string {
  return s.count === 0 ? `No ${what} yet` : `Median of ${s.count} ${what}${s.count === 1 ? '' : 's'}`
}

/** MVP figures are averages; a missing measurement stays unavailable (never zero). */
function mean(s: Stats): string {
  return s.meanMs === null ? '—' : durationLabel(s.meanMs)
}

function averageOf(s: Stats, what: string): string {
  return s.count === 0 ? `Not measured yet` : `Average of ${s.count} ${what}${s.count === 1 ? '' : 's'}`
}

/**
 * Stage 8B.1 MVP: the employee's "Mark as cleaned" closes the task. Business figures only, from
 * the stored staff actions of this scope; none is verified physical cleaning time.
 */
function StaffConfirmedCards({ f }: { f: WorkflowFigures }) {
  return (
    <>
      <div className="grid grid-cols-2 divide-x divide-y overflow-hidden rounded-xl border lg:grid-cols-3">
        <StatCard
          testId="wf-outstanding"
          icon={BellRing}
          title="Outstanding requests"
          value={f.outstanding}
          tone={f.outstanding ? 'check' : 'default'}
          caption={`${f.unassigned} need cleaning · ${f.assigned} in progress`}
        />
        <StatCard
          testId="wf-completed"
          icon={CheckCheck}
          title="Completed requests"
          value={f.completed}
          caption="Marked cleaned by staff"
          note={
            [
              f.closedByCamera ? `${f.closedByCamera} closed by the camera before anyone took ${f.closedByCamera === 1 ? 'it' : 'them'}` : null,
              f.repeatAlerts ? `${f.repeatAlerts} repeat alert${f.repeatAlerts === 1 ? '' : 's'} for a table already cleaned, not counted` : null,
            ]
              .filter(Boolean)
              .join(' · ') || undefined
          }
        />
        <StatCard
          testId="wf-review"
          icon={TriangleAlert}
          title="Needs review"
          value={f.requiringReview}
          tone={f.requiringReview ? 'check' : 'default'}
          caption={
            [f.reoccupied ? `${f.reoccupied} reoccupied before clearing` : null, f.unconfirmed ? `${f.unconfirmed} closed without a clear table` : null]
              .filter(Boolean)
              .join(' · ') || 'Still in use or reoccupied before clearing'
          }
        />
        <StatCard
          testId="wf-alert-to-claim"
          icon={Hand}
          title="Average response time"
          value={mean(f.alertToClaim)}
          caption={averageOf(f.alertToClaim, 'task')}
          note="Alert to “I’ll take it”."
        />
        <StatCard
          testId="wf-assign-to-complete"
          icon={CheckCheck}
          title="Average claim to completion"
          value={mean(f.assignmentToCompletion)}
          caption={averageOf(f.assignmentToCompletion, 'task')}
          note="“I’ll take it” to “Mark as cleaned”."
        />
        <StatCard
          testId="wf-alert-to-complete"
          icon={Timer}
          title="Average alert to completion"
          value={mean(f.alertToCompletion)}
          caption={averageOf(f.alertToCompletion, 'task')}
          note="Alert to “Mark as cleaned”."
        />
        <StatCard
          testId="wf-monitoring-disabled"
          icon={EyeOff}
          title="Monitoring disabled"
          value={f.monitoringDisabled}
          caption="Requests closed without cleaning"
          note="Dirty monitoring was switched off. Never counted as completed."
        />
        <div className="col-span-2 flex min-w-0 flex-col gap-1.5 px-5 py-4 lg:px-6" data-testid="wf-by-employee">
          <h3 className="flex items-center gap-2 text-[14px] font-semibold text-muted-foreground">
            <Users aria-hidden="true" className="size-[18px] text-brand" />
            Completed per employee
          </h3>
          {f.byActor.length === 0 ? (
            <p className="text-[14px] text-muted-foreground">No completions yet.</p>
          ) : (
            <dl className="tnum grid grid-cols-[1fr_auto] gap-x-3 gap-y-0.5 text-[14px]">
              {f.byActor.map((a) => (
                <div key={a.actorId} className="contents" data-testid="wf-employee" data-actor={a.actorId} data-completed={a.completed}>
                  <dt>
                    {a.actorId}
                    {!a.actorVerified && <span className="text-xs text-muted-foreground"> · unverified name</span>}
                  </dt>
                  <dd className="font-bold">{a.completed}</dd>
                </div>
              ))}
            </dl>
          )}
        </div>
      </div>
      <p className="text-xs text-muted-foreground" data-testid="wf-note">
        Completed means an employee pressed “Mark as cleaned”; the camera does not verify it. Times are between the alert and button presses on the replay
        timeline, not verified physical cleaning time. A dash means not measured.
        {f.source === 'replay' ? ' Actions in this browser only.' : ' Employee names are unverified, scoped to this shared session.'}
      </p>
    </>
  )
}


/**
 * Stage 7 Manager figures: response and turnaround from the cleaning workflow, with the
 * split between staff-reported and camera-verified completions. Every figure is a measured
 * interval between recorded events; none is hands-on cleaning time.
 */
export function WorkflowPanel() {
  const { figures: f, scope, reason } = useWorkflowFigures()
  return (
    <section aria-labelledby="workflow-title" className="flex flex-col gap-3 rounded-2xl border bg-card p-5" data-testid="workflow-panel">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 id="workflow-title" className="text-[21px] font-bold tracking-[-0.02em]">
          Cleaning workflow
        </h2>
        {f && (
          <p className="tnum text-sm text-muted-foreground" data-testid="workflow-scope">
            {scope} · at {clockLabel(f.atMs)}
          </p>
        )}
      </div>
      {!f ? (
        <p className="text-sm text-muted-foreground" role="status">
          {reason}
        </p>
      ) : !f.cameraVerification ? (
        <StaffConfirmedCards f={f} />
      ) : (
        <>
          <div className="grid grid-cols-2 divide-x divide-y overflow-hidden rounded-xl border lg:grid-cols-3">
            <StatCard
              testId="wf-outstanding"
              icon={BellRing}
              title="Outstanding requests"
              value={f.outstanding}
              tone={f.outstanding ? 'check' : 'default'}
              caption={`${f.unassigned} unassigned · ${f.assigned} assigned`}
            />
            <StatCard
              testId="wf-review"
              icon={TriangleAlert}
              title="Requiring review"
              value={f.requiringReview}
              tone={f.requiringReview ? 'check' : 'default'}
              caption={
                [
                  f.reoccupied ? `${f.reoccupied} reoccupied before clearing` : null,
                  f.unconfirmed ? `${f.unconfirmed} closed without camera confirmation` : null,
                  f.verificationUnavailable ? `${f.verificationUnavailable} cannot be verified by camera` : null,
                ]
                  .filter(Boolean)
                  .join(' · ') || 'Camera still uncleared, still in use or reoccupied'
              }
            />
            <StatCard
              testId="wf-monitoring-disabled"
              icon={EyeOff}
              title="Monitoring disabled"
              value={f.monitoringDisabled}
              caption="Requests closed without cleaning"
              note="Dirty monitoring was switched off. Never counted as cleaned or camera verified."
            />
            <StatCard testId="wf-alert-to-claim" icon={Hand} title="Alert to claim" value={median(f.alertToClaim)} caption={sample(f.alertToClaim, 'claim')} />
            <StatCard
              testId="wf-assign-to-complete"
              icon={CheckCheck}
              title="Claim to marked cleaned"
              value={median(f.assignmentToCompletion)}
              caption={sample(f.assignmentToCompletion, 'completion')}
              note="Between two button presses, not hands-on cleaning time."
            />
            <StatCard
              testId="wf-complete-to-verify"
              icon={ScanEye}
              title="Marked cleaned to camera confirmation"
              value={median(f.completionToVerification)}
              caption={sample(f.completionToVerification, 'verified completion')}
            />
            <StatCard
              testId="wf-alert-to-ready"
              icon={BellRing}
              title="Alert to camera confirmation"
              value={median(f.alertToReady)}
              caption={sample(f.alertToReady, 'camera-verified table')}
              note="Not hands-on cleaning time."
            />
            <StatCard
              testId="wf-dirty-to-ready"
              icon={Timer}
              title="Dirty to ready"
              value={median(f.dirtyToReady)}
              caption={sample(f.dirtyToReady, 'camera-verified table')}
              note="Observed dirty classification to camera-confirmed clear."
            />
            <StatCard
              testId="wf-occupancy"
              icon={Armchair}
              title="Guests seated"
              value={median(f.occupancyDuration)}
              caption={sample(f.occupancyDuration, 'visit')}
              note="Arrival to departure as reported by the camera pipeline."
            />
            <StatCard
              testId="wf-dirty-duration"
              icon={Timer}
              title="Left uncleared"
              value={median(f.dirtyDuration)}
              caption={sample(f.dirtyDuration, 'camera-verified table')}
              note="Guests left to the first clear view of the table."
            />
            <StatCard
              testId="wf-turnaround"
              icon={RefreshCw}
              title="Table turnaround"
              value={median(f.turnaround)}
              caption={sample(f.turnaround, 'camera-verified table')}
              note="Guests left to the camera confirming the table ready."
            />
            <div className="flex min-w-0 flex-col gap-1.5 px-5 py-4 lg:px-6" data-testid="wf-completions">
              <h3 className="flex items-center gap-2 text-[14px] font-semibold text-muted-foreground">
                <ScanEye aria-hidden="true" className="size-[18px] text-brand" />
                Completions
              </h3>
              <dl className="tnum grid grid-cols-[1fr_auto] gap-x-3 gap-y-0.5 text-[14px]">
                <dt>Staff, then camera verified</dt>
                <dd className="font-bold" data-testid="wf-verified-after-staff">
                  {f.completions.cameraVerifiedAfterStaff}
                </dd>
                <dt>Staff only, not verified</dt>
                <dd className="font-bold" data-testid="wf-manual-only">
                  {f.completions.staffOnlyUnverified}
                </dd>
                <dt>Camera only</dt>
                <dd className="font-bold" data-testid="wf-camera-only">
                  {f.completions.cameraOnly}
                </dd>
              </dl>
            </div>
          </div>
          <p className="text-xs text-muted-foreground">
            Times are between recorded events on the replay timeline; none is hands-on cleaning time. Camera verified means the camera saw a sustained clear surface, not sanitation; a monitoring switch-off or guests sitting down never count.
            {f.graceMs !== null ? ` A review is requested when the camera has not confirmed ${Math.round(f.graceMs / 1000)} s after “Mark as cleaned”.` : ''}
            {f.source === 'replay' ? ' Actions in this browser only.' : ' Actor names are unverified.'}
          </p>
        </>
      )}
    </section>
  )
}
