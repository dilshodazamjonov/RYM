import { BellRing, CheckCheck, ListChecks, Users } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { useWorkflowFigures } from '@/components/app/useWorkflowFigures'
import { clockLabel, durationLabel } from '@/domain/format'
import type { Stats } from '@/domain/workflow'
import { cn } from '@/lib/utils'

function Tile({ icon: Icon, label, value, caption, tone, testId }: { icon: typeof BellRing; label: string; value: number; caption: string; tone?: 'check'; testId: string }) {
  return (
    <div className="flex min-w-0 flex-col gap-0.5 rounded-xl bg-secondary/60 px-4 py-3" data-testid={testId}>
      <p className="flex items-center gap-1.5 text-[13px] font-semibold text-muted-foreground">
        <Icon aria-hidden="true" className="size-4 text-brand" />
        {label}
      </p>
      <p className={cn('tnum text-[28px] leading-tight font-bold tracking-[-0.03em]', tone === 'check' && value > 0 && 'text-check')}>{value}</p>
      <p className="text-[12px] text-muted-foreground">{caption}</p>
    </div>
  )
}

/** One average with a bar scaled to the longest of the three; a missing measurement shows a dash, never zero. */
function TimeRow({ label, hint, s, max, testId }: { label: string; hint: string; s: Stats; max: number; testId: string }) {
  return (
    <div className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-3 gap-y-1" data-testid={testId}>
      <p className="min-w-0 text-[14px]">
        <span className="font-semibold">{label}</span> <span className="text-[12px] text-muted-foreground">{hint}</span>
      </p>
      <p className="tnum text-right text-[15px] font-bold">{s.meanMs === null ? '—' : durationLabel(s.meanMs)}</p>
      <span className="col-span-2 h-1.5 overflow-hidden rounded-full bg-muted" aria-hidden="true">
        <span className="block h-full rounded-full bg-brand" style={{ width: `${s.meanMs !== null && max > 0 ? (s.meanMs / max) * 100 : 0}%` }} />
      </span>
    </div>
  )
}

/**
 * Staff performance (MVP: the employee's "Mark as cleaned" closes the task). Averages between the
 * alert and button presses on the replay timeline; never verified physical cleaning time.
 */
export function StaffPerformance({ apiOutstanding, apiRaised }: { apiOutstanding: number; apiRaised: number }) {
  const { figures: f, scope, reason } = useWorkflowFigures()
  return (
    <section aria-labelledby="staff-title" className="flex min-w-0 flex-col gap-4 rounded-2xl border bg-card p-5" data-testid="workflow-panel" data-measured={f ? 'true' : 'false'}>
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 id="staff-title" className="text-[19px] font-bold tracking-[-0.02em]">
          Staff performance
        </h2>
        {f && (
          <p className="tnum text-[13px] text-muted-foreground" data-testid="workflow-scope">
            {scope} · at {clockLabel(f.atMs)}
          </p>
        )}
      </div>
      {!f ? (
        <>
          <div className="grid grid-cols-2 gap-2">
            <Tile icon={BellRing} label="Outstanding" value={apiOutstanding} caption="Open cleaning requests" tone="check" testId="wf-outstanding" />
            <Tile icon={ListChecks} label="Raised" value={apiRaised} caption="Cleaning alerts in this period" testId="wf-raised" />
          </div>
          <p className="text-sm text-muted-foreground" role="status">
            {reason}
          </p>
          <Button variant="outline" size="sm" className="self-start" asChild>
            <a href="#/staff">
              <ListChecks data-icon="inline-start" />
              Open floor tasks
            </a>
          </Button>
        </>
      ) : (
        <>
          <div className="grid grid-cols-2 gap-2">
            <Tile icon={BellRing} label="Outstanding" value={f.outstanding} caption={`${f.unassigned} waiting · ${f.assigned} in progress`} tone="check" testId="wf-outstanding" />
            <Tile icon={CheckCheck} label="Completed" value={f.completed} caption="Marked cleaned by staff" testId="wf-completed" />
          </div>
          {(f.requiringReview > 0 || f.monitoringDisabled > 0) && (
            <p className="text-[13px] text-muted-foreground" data-testid="wf-review">
              {[
                f.requiringReview ? `${f.requiringReview} need${f.requiringReview === 1 ? 's' : ''} review` : null,
                f.monitoringDisabled ? `${f.monitoringDisabled} closed with monitoring switched off` : null,
              ]
                .filter(Boolean)
                .join(' · ')}
            </p>
          )}
          <div className="flex flex-col gap-3">
            <h3 className="text-[13px] font-semibold text-muted-foreground">Average times</h3>
            {(() => {
              const max = Math.max(0, f.alertToClaim.meanMs ?? 0, f.assignmentToCompletion.meanMs ?? 0, f.alertToCompletion.meanMs ?? 0)
              return (
                <>
                  <TimeRow testId="wf-alert-to-claim" label="Alert to claim" hint={countHint(f.alertToClaim)} s={f.alertToClaim} max={max} />
                  <TimeRow testId="wf-assign-to-complete" label="Claim to completion" hint={countHint(f.assignmentToCompletion)} s={f.assignmentToCompletion} max={max} />
                  <TimeRow testId="wf-alert-to-complete" label="Alert to completion" hint={countHint(f.alertToCompletion)} s={f.alertToCompletion} max={max} />
                </>
              )
            })()}
          </div>
          <div className="flex flex-col gap-1.5" data-testid="wf-by-employee">
            <h3 className="flex items-center gap-1.5 text-[13px] font-semibold text-muted-foreground">
              <Users aria-hidden="true" className="size-4 text-brand" />
              Completed per employee
            </h3>
            {f.byActor.length === 0 ? (
              <p className="text-[14px] text-muted-foreground">No completions yet.</p>
            ) : (
              <dl className="tnum grid grid-cols-[1fr_auto] gap-x-3 gap-y-0.5 text-[14px]">
                {f.byActor.map((a) => (
                  <div key={a.actorId} className="contents" data-testid="wf-employee" data-actor={a.actorId} data-completed={a.completed}>
                    <dt className="truncate">{a.actorId}</dt>
                    <dd className="font-bold">{a.completed}</dd>
                  </div>
                ))}
              </dl>
            )}
          </div>
        </>
      )}
    </section>
  )
}

function countHint(s: Stats): string {
  return s.count === 0 ? 'not measured yet' : `${s.count} task${s.count === 1 ? '' : 's'}`
}
