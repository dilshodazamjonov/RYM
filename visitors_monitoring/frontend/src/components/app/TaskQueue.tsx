import { Check, CheckCheck, Clock3, EyeOff, Hand, ScanEye, SearchCheck, TriangleAlert } from 'lucide-react'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Spinner } from '@/components/ui/spinner'
import { Empty, EmptyDescription, EmptyHeader, EmptyMedia, EmptyTitle } from '@/components/ui/empty'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import type { TableMeta } from '@/data/types'
import { clockLabel, durationLabel, tableName, tableNumber } from '@/domain/format'
import { activeQueue, resolvedHistory, type IncidentHistoryKind, type IncidentView } from '@/domain/projection'
import { useSession } from '@/state/session'
import { CleaningSteps } from './CleaningSteps'
import { incidentLabel, incidentTone, TONE_CLASSES } from './status'

const HISTORY_LABEL: Record<IncidentHistoryKind, string> = {
  opened: 'Cleaning request opened',
  acknowledged: 'You took it',
  still_in_use: 'Marked still in use',
  review_needed: 'Guests sat down before clearing',
  camera_lost: 'Camera view lost',
  camera_restored: 'Camera view restored',
  resolved: 'Camera confirmed a clear surface',
  completed: 'Marked cleaned',
  verification_review: 'Camera still sees it uncleared · review requested',
}

/** One line saying where staff actions go. */
function StaffModeNote() {
  const { staffMode, shared, sourceKind } = useSession()
  const text =
    staffMode === 'shared'
      ? `Saved to shared session ${shared.sessionId}, so every browser in it sees the same task. Names are unverified demo labels.`
      : staffMode === 'needs-session'
        ? 'Start or join a shared session to claim tasks.'
        : staffMode === 'checking'
          ? 'Checking the shared session…'
          : sourceKind === 'api'
            ? 'Shared actions are not enabled on this API, so actions stay in this browser on the replay timeline.'
            : 'Sample data: actions stay in this browser on the replay timeline.'
  return (
    <p className="text-xs text-muted-foreground" data-testid="staff-mode-note">
      {text}
    </p>
  )
}

function TaskCard({
  incident,
  meta,
  atMs,
  selected,
  onSelect,
  compact,
}: {
  incident: IncidentView
  meta: TableMeta | undefined
  atMs: number
  selected: boolean
  onSelect: () => void
  compact?: boolean
}) {
  const { act, sourceKind, analytics, staffMode, shared } = useSession()
  const pendingAction = staffMode === 'shared' ? shared.pending[incident.incidentId] : undefined
  const notice = staffMode === 'shared' ? shared.notice[incident.incidentId] : undefined
  const sending = pendingAction?.state === 'sending'
  const canAct = staffMode === 'local' || staffMode === 'shared'
  const me = staffMode === 'shared' ? shared.actorId : null
  // "Mark as cleaned": the assigned employee only (the API checks again); never faked locally on an API that cannot store it.
  const assigned =
    incident.acknowledgedAtMs !== null && incident.completedAtMs === null && (incident.status === 'acknowledged' || incident.status === 'review')
  const assignee = incident.acknowledgedBy
  const completionUnsupported = staffMode === 'shared' && shared.completionSupported === false
  const mine = staffMode === 'local' || (staffMode === 'shared' && assignee === shared.actorId)
  const canComplete = canAct && assigned && mine && !completionUnsupported
  const closedByStaff = incident.status === 'completed' || incident.status === 'verify_review'
  const tone = incidentTone(incident.status)
  const toneCls = TONE_CLASSES[tone]
  const resolved = incident.status === 'resolved'
  // Backend API: use the API's elapsed_since_open_ms when its snapshot is at this exact instant.
  const snap = sourceKind === 'api' && analytics.snapshot?.asOfMs === atMs ? analytics.snapshot : null
  const apiIncident = snap?.incidents.incidents.find((i) => i.incident_id === incident.incidentId && i.camera_id === incident.cameraId)
  const apiElapsed = resolved ? apiIncident?.alert_to_resolution_ms : apiIncident?.elapsed_since_open_ms
  const localElapsed = (resolved ? (incident.resolvedAtMs ?? atMs) : atMs) - incident.openedAtMs
  const elapsed = apiElapsed ?? localElapsed
  const timerSource = apiElapsed != null ? 'api' : 'replay'
  const expanded = selected && !resolved
  const panelId = `task-${incident.key.replace(/\W/g, '_')}`

  return (
    <li
      data-testid={`task-${incident.tableId}`}
      data-status={incident.status}
      className={cn(
        'overflow-hidden rounded-2xl border bg-card transition-[border-color,background-color,box-shadow] duration-200',
        expanded && incident.status === 'open' && 'border-check-edge bg-check-soft/60 shadow-[0_0_0_1px_var(--check-edge)]',
        expanded && incident.status === 'acknowledged' && 'border-progress-edge shadow-[0_0_0_1px_var(--progress-edge)]',
        expanded && incident.status === 'review' && 'border-unknown-edge shadow-[0_0_0_1px_var(--unknown-edge)]',
        expanded && incident.status === 'completed' && 'border-good-edge shadow-[0_0_0_1px_var(--good-edge)]',
        expanded && incident.status === 'verify_review' && 'border-check-edge bg-check-soft/60 shadow-[0_0_0_1px_var(--check-edge)]',
      )}
    >
      <button
        type="button"
        onClick={onSelect}
        aria-expanded={resolved ? undefined : expanded}
        aria-controls={resolved ? undefined : panelId}
        className="flex w-full items-start gap-3.5 p-3.5 text-left transition-colors duration-150 hover:bg-muted/40 sm:gap-4 sm:p-4"
      >
        <span
          className={cn(
            'tnum grid h-14 w-[52px] shrink-0 place-items-center rounded-xl text-[26px] font-bold tracking-[-0.04em]',
            toneCls.soft,
            toneCls.text,
            tone === 'check' && 'bg-check-fill/55',
          )}
          aria-hidden="true"
        >
          {tableNumber(incident.tableId)}
        </span>
        <span className="flex min-w-0 flex-1 flex-col">
          <span className="flex items-baseline justify-between gap-2">
            <span className="truncate text-[18px] font-bold tracking-[-0.02em]">{tableName(incident.tableId)}</span>
            <span
              className={cn('tnum flex shrink-0 items-center gap-1.5 text-[15px] font-bold', toneCls.text)}
              data-testid="task-timer"
              data-source={timerSource}
              data-ms={elapsed}
            >
              {resolved ? <Check aria-hidden="true" className="size-4" /> : <Clock3 aria-hidden="true" className="size-4" />}
              {clockLabel(elapsed)}
            </span>
          </span>
          <span className="flex items-baseline justify-between gap-2 text-sm text-muted-foreground">
            <span className="truncate">{meta?.zone ?? `Camera ${incident.cameraId}`}</span>
            <span className="shrink-0 text-xs">{resolved ? 'open for' : 'since alert'}</span>
          </span>
          <span className={cn('mt-0.5 text-[13px] font-semibold', toneCls.text)} data-testid="task-label">
            {incidentLabel(incident, me)}
          </span>
          {incident.cameraUnavailable && (
            <span className="mt-1 flex items-center gap-1.5 text-[13px] font-semibold text-unknown">
              <EyeOff aria-hidden="true" className="size-3.5" /> Camera view lost. Check in person.
            </span>
          )}
        </span>
      </button>

      {expanded && (
        <div id={panelId} className="flex flex-col gap-3 border-t px-3.5 pt-3 pb-3.5 sm:px-4 sm:pb-4">
          {assigned && (
            <div className="flex flex-col gap-1.5">
              <Button
                size="lg"
                className="h-14 w-full bg-good text-[17px] font-bold text-white hover:bg-good/90"
                disabled={!canComplete || sending}
                onClick={() => act(incident.key, 'staff_completed')}
                data-testid="mark-cleaned"
              >
                {sending && pendingAction?.actionType === 'staff_completed' ? <Spinner data-icon="inline-start" /> : <CheckCheck data-icon="inline-start" />}
                Mark as cleaned
              </Button>
              {!mine && assignee && (
                <p className="text-[13px] text-muted-foreground" data-testid="mark-cleaned-note">
                  Assigned to {assignee}. Only they can mark it cleaned.
                </p>
              )}
              {completionUnsupported && (
                <p className="text-[13px] text-muted-foreground" data-testid="mark-cleaned-note">
                  This API cannot store completions yet. The camera will still close the task.
                </p>
              )}
            </div>
          )}
          {!closedByStaff && (
          <div className={cn('grid gap-2', incident.status === 'open' ? 'grid-cols-2' : 'grid-cols-1')}>
            {incident.status !== 'acknowledged' && (
              <Button size="lg" disabled={!canAct || sending} onClick={() => act(incident.key, 'acknowledge')}>
                {sending && pendingAction?.actionType === 'acknowledge' ? <Spinner data-icon="inline-start" /> : <Check data-icon="inline-start" />}
                I’ll take it
              </Button>
            )}
            {incident.status !== 'review' ? (
              <Button size="lg" variant="outline" disabled={!canAct || sending} onClick={() => act(incident.key, 'still_in_use')}>
                {sending && pendingAction?.actionType === 'still_in_use' ? <Spinner data-icon="inline-start" /> : <Hand data-icon="inline-start" />}
                Still in use
              </Button>
            ) : null}
          </div>
          )}
          {pendingAction && pendingAction.state !== 'sending' && (
            <div
              role="alert"
              data-testid="action-error"
              className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-check-edge/50 bg-check-soft px-3 py-2 text-[13px] font-semibold text-check"
            >
              <span>
                {pendingAction.state === 'uncertain' ? 'Not confirmed. ' : 'Not stored. '}
                {pendingAction.message}
              </span>
              {pendingAction.state === 'uncertain' && (
                <Button size="sm" variant="outline" onClick={() => void shared.retry(incident.incidentId)}>
                  Retry same action
                </Button>
              )}
            </div>
          )}
          {notice && !pendingAction && (
            <p className="text-[13px] font-semibold text-good" role="status" data-testid="action-notice">
              {notice}
            </p>
          )}
          {incident.status === 'completed' && (
            <p className="flex items-start gap-2 text-sm font-semibold text-good" data-testid="verification-note" data-verification={incident.verification}>
              {incident.verification === 'unavailable' ? (
                <>
                  <EyeOff aria-hidden="true" className="mt-0.5 size-4 shrink-0" /> Verification unavailable: the camera cannot see this table. The manual
                  completion stands.
                </>
              ) : (
                <>
                  <ScanEye aria-hidden="true" className="mt-0.5 size-4 shrink-0" /> Assignment closed. Waiting for the camera to confirm a clear surface.
                </>
              )}
            </p>
          )}
          {incident.status === 'verify_review' && (
            <p className="flex items-start gap-2 text-sm font-semibold text-check" role="status" data-testid="verification-note" data-verification={incident.verification}>
              <TriangleAlert aria-hidden="true" className="mt-0.5 size-4 shrink-0" /> Marked cleaned at {clockLabel(incident.completedAtMs ?? 0)}, but the camera
              still reports it uncleared after {Math.round((incident.verificationGraceMs ?? 0) / 1000)} s. Please check the table.
            </p>
          )}
          <CleaningSteps incident={incident} atMs={atMs} me={me} />
          {!compact && (
            <details className="text-[13px]" data-testid="audit-history">
              <summary className="cursor-pointer font-semibold text-muted-foreground">Audit history</summary>
            <ol className="mt-1.5 flex flex-col gap-1.5" aria-label={`History for ${tableName(incident.tableId)}`}>
              {incident.history.map((h, i) => (
                <li key={`${h.kind}-${h.atMs}-${i}`} className="flex items-baseline gap-2">
                  <span className="tnum w-11 shrink-0 font-semibold text-muted-foreground">{clockLabel(h.atMs)}</span>
                  <span>
                    {h.actor && h.kind === 'acknowledged'
                      ? `Claimed · ${h.actor}`
                      : h.actor && h.kind === 'still_in_use'
                        ? `Marked still in use · ${h.actor}`
                        : h.actor && h.kind === 'completed'
                          ? `Marked cleaned · ${h.actor}`
                          : HISTORY_LABEL[h.kind]}
                  </span>
                  {h.local && <span className="text-xs text-muted-foreground">(this browser)</span>}
                </li>
              ))}
            </ol>
            </details>
          )}
          <StaffModeNote />
        </div>
      )}

      {resolved && selected && (
        <div className="border-t px-4 pt-3">
          <CleaningSteps incident={incident} atMs={atMs} me={me} />
        </div>
      )}
      {resolved && selected && (
        <dl className="grid grid-cols-2 gap-x-4 gap-y-1 px-4 py-3 text-[13px]" data-testid="resolved-measures">
          <dt className="text-muted-foreground">Alert to resolution</dt>
          <dd className="tnum font-semibold" data-testid="alert-to-resolution">
            {durationLabel(apiIncident?.alert_to_resolution_ms ?? localElapsed)}
          </dd>
          {apiIncident?.dirty_to_resolution_ms != null && (
            <>
              <dt className="text-muted-foreground">Dirty to resolution</dt>
              <dd className="tnum font-semibold" data-testid="dirty-to-resolution">
                {durationLabel(apiIncident.dirty_to_resolution_ms)}
              </dd>
            </>
          )}
          <dt className="text-muted-foreground">Producer duration_ms</dt>
          <dd className="tnum font-semibold">
            {durationLabel(incident.reportedResolvedDurationMs ?? 0)}
            {incident.hasDiagnostics ? ' (differs)' : ''}
          </dd>
          <dd className="col-span-2 text-xs text-muted-foreground">Neither measures hands-on cleaning time.</dd>
        </dl>
      )}
    </li>
  )
}

export function TaskQueue({ compact = false, className }: { compact?: boolean; className?: string }) {
  const { projection, run, selectedTableId, selectTable } = useSession()
  if (!projection || !run) return null
  const active = activeQueue(projection.incidents)
  const done = resolvedHistory(projection.incidents)
  const metaFor = (tableId: string) => run.tables.find((t) => t.tableId === tableId)
  const list = (items: IncidentView[]) => (
    <ul className="flex flex-col gap-3" aria-label="Cleaning tasks">
      {items.map((incident) => (
        <TaskCard
          key={incident.key}
          incident={incident}
          meta={metaFor(incident.tableId)}
          atMs={projection.atMs}
          selected={selectedTableId === incident.tableId}
          onSelect={() => selectTable(selectedTableId === incident.tableId ? null : incident.tableId)}
          compact={compact}
        />
      ))}
    </ul>
  )

  return (
    <Tabs defaultValue="active" className={cn('flex min-h-0 flex-col gap-3', className)}>
      <TabsList variant="segment">
        <TabsTrigger value="active" className="tnum">
          Active · {active.length}
        </TabsTrigger>
        <TabsTrigger value="history" className="tnum">
          History · {done.length}
        </TabsTrigger>
      </TabsList>
      <TabsContent value="active" className="min-h-0 flex-1">
        {active.length === 0 ? (
          <Empty className="border border-dashed bg-card py-8">
            <EmptyHeader>
              <EmptyMedia variant="icon">
                <SearchCheck />
              </EmptyMedia>
              <EmptyTitle>All caught up</EmptyTitle>
              <EmptyDescription>No open cleaning requests at {clockLabel(projection.atMs)}.</EmptyDescription>
            </EmptyHeader>
          </Empty>
        ) : (
          list(active)
        )}
      </TabsContent>
      <TabsContent value="history" className="min-h-0 flex-1">
        {done.length === 0 ? (
          <Empty className="border border-dashed bg-card py-8">
            <EmptyHeader>
              <EmptyTitle>Nothing cleared yet</EmptyTitle>
              <EmptyDescription>Tables confirmed clear by the camera appear here.</EmptyDescription>
            </EmptyHeader>
          </Empty>
        ) : (
          list(done)
        )}
      </TabsContent>
    </Tabs>
  )
}
