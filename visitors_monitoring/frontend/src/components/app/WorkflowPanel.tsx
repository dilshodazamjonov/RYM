import { BellRing, CheckCheck, Hand, ScanEye, Sparkles, TriangleAlert } from 'lucide-react'
import { clockLabel, durationLabel } from '@/domain/format'
import { workflowFromApi, workflowFromProjection, type Stats, type WorkflowFigures } from '@/domain/workflow'
import { useSession } from '@/state/session'
import { StatCard } from './StatCard'

function median(s: Stats): string {
  return s.medianMs === null ? '—' : durationLabel(s.medianMs)
}

function sample(s: Stats, what: string): string {
  return s.count === 0 ? `No ${what} yet` : `Median of ${s.count} ${what}${s.count === 1 ? '' : 's'}`
}

/** Which figures the Manager can show, and from where. Null when there is nothing honest to show. */
function useWorkflowFigures(): { figures: WorkflowFigures | null; scope: string; reason: string | null } {
  const { projection, staffMode, shared, sourceKind } = useSession()
  if (staffMode === 'shared') {
    const w = shared.board?.workflow
    if (w) return { figures: workflowFromApi(w), scope: `Shared session ${shared.sessionId}`, reason: null }
    if (shared.completionSupported === false)
      return { figures: null, scope: '', reason: 'This API does not report staff completions yet. Camera figures above are unchanged.' }
    return { figures: null, scope: '', reason: 'Loading the shared session…' }
  }
  if (staffMode === 'local' && projection) {
    return {
      figures: workflowFromProjection(projection),
      scope: sourceKind === 'api' ? 'This browser (shared actions are not enabled on this API)' : 'This browser’s replay actions',
      reason: null,
    }
  }
  return { figures: null, scope: '', reason: 'Join or start a shared session on Floor tasks to measure staff response.' }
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
              caption={f.verificationUnavailable ? `${f.verificationUnavailable} cannot be verified by camera` : 'Camera still uncleared, or still in use'}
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
              testId="wf-dirty-to-ready"
              icon={Sparkles}
              title="Dirty to ready"
              value={median(f.dirtyToReady)}
              caption={sample(f.dirtyToReady, 'camera-verified table')}
              note="Observed dirty start to camera-confirmed clear."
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
                <dt>Staff only, not verified yet</dt>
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
            Times are between recorded events on the replay timeline. Camera verified means a clear surface was seen, not sanitation.
            {f.graceMs !== null ? ` A review is requested when the camera has not confirmed ${Math.round(f.graceMs / 1000)} s after “Mark as cleaned”.` : ''}
            {f.source === 'replay' ? ' Actions in this browser only.' : ' Actor names are unverified demo labels.'}
          </p>
        </>
      )}
    </section>
  )
}
