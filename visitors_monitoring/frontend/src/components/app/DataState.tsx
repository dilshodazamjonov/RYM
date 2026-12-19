import type { ReactNode } from 'react'
import { AlertTriangle, CheckCircle2, CloudOff, Database, RefreshCw, TriangleAlert } from 'lucide-react'
import { reconcile } from '@/data/api/reconcile'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Empty, EmptyContent, EmptyDescription, EmptyHeader, EmptyMedia, EmptyTitle } from '@/components/ui/empty'
import { Select, SelectContent, SelectGroup, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import { Spinner } from '@/components/ui/spinner'
import { clockLabel } from '@/domain/format'
import { useSession } from '@/state/session'

/** Run and camera selection for the API source. */
export function ApiBar() {
  const { sourceKind, api, run } = useSession()
  if (sourceKind !== 'api') return null
  const loading = api.runsStatus === 'loading' || api.eventsStatus === 'loading'
  return (
    <div className="flex flex-wrap items-center gap-3 rounded-xl border bg-card px-3 py-2" aria-label="API selection" role="group">
      <Database aria-hidden="true" className="size-4 text-live" />
      <span className="text-sm font-semibold">Backend API</span>
      <Select value={api.runId ?? undefined} onValueChange={api.selectRun} disabled={api.runs.length === 0}>
        <SelectTrigger aria-label="Run" className="h-10 min-w-44">
          <SelectValue placeholder="No runs" />
        </SelectTrigger>
        <SelectContent>
          <SelectGroup>
            {api.runs.map((r) => (
              <SelectItem key={r.run_id} value={r.run_id}>
                {r.run_id} · {r.mode}, {r.status}
              </SelectItem>
            ))}
          </SelectGroup>
        </SelectContent>
      </Select>
      <Select value={api.cameraId ?? undefined} onValueChange={api.selectCamera} disabled={!run || run.cameraIds.length < 2}>
        <SelectTrigger aria-label="Camera" className="h-10 min-w-36">
          <SelectValue placeholder="Camera" />
        </SelectTrigger>
        <SelectContent>
          <SelectGroup>
            {(run?.cameraIds ?? []).map((c) => (
              <SelectItem key={c} value={c}>
                Camera {c}
              </SelectItem>
            ))}
          </SelectGroup>
        </SelectContent>
      </Select>
      {loading && (
        <span className="flex items-center gap-2 text-sm text-muted-foreground">
          <Spinner /> Reading events…
        </span>
      )}
      {api.eventsStatus === 'ready' && run && (
        <span className="tnum text-sm text-muted-foreground">
          {run.timeline.events.length} events · {api.pages} {api.pages === 1 ? 'page' : 'pages'}
        </span>
      )}
      <SyncChip />
      <Button variant="outline" size="lg" className="ml-auto" onClick={api.retry} disabled={loading}>
        <RefreshCw data-icon="inline-start" />
        Reload
      </Button>
    </div>
  )
}

/** Backend snapshot freshness and agreement with the local replay at the same instant. */
export function SyncChip({ testId, srOnly = false }: { testId?: string; srOnly?: boolean } = {}) {
  return srOnly ? (
    <span className="sr-only">
      <SyncChipInner testId={testId} />
    </span>
  ) : (
    <SyncChipInner testId={testId} />
  )
}

function SyncChipInner({ testId }: { testId?: string }) {
  const { analytics, projection, run } = useSession()
  if (!run) return null
  const r = reconcile(projection, analytics.snapshot)
  if (analytics.status === 'error') {
    return (
      <span className="flex items-center gap-1.5 text-sm font-semibold text-destructive" data-testid={testId} data-state="error">
        <AlertTriangle aria-hidden="true" className="size-4" /> Analytics unavailable: {analytics.error}
      </span>
    )
  }
  if (!analytics.snapshot) {
    return (
      <span className="flex items-center gap-2 text-sm text-muted-foreground" data-testid={testId} data-state="syncing">
        <Spinner /> Syncing analytics…
      </span>
    )
  }
  const at = clockLabel(analytics.snapshot.asOfMs)
  return (
    <span
      className={
        r.status === 'mismatch'
          ? 'flex items-center gap-1.5 text-sm font-semibold text-check'
          : 'flex items-center gap-1.5 text-sm font-semibold text-good'
      }
      data-testid={testId}
      data-state={r.status}
      data-as-of={analytics.snapshot.asOfMs}
      title={r.problems.join('; ') || undefined}
    >
      {r.status === 'mismatch' ? <AlertTriangle aria-hidden="true" className="size-4" /> : <CheckCircle2 aria-hidden="true" className="size-4" />}
      <span className="tnum">
        {r.status === 'match'
          ? `API snapshot ${at} matches replay`
          : r.status === 'mismatch'
            ? `API ${at} differs: ${r.problems[0]}`
            : `API snapshot ${at} · ${analytics.snapshot.latencyMs} ms`}
      </span>
    </span>
  )
}

/** Renders children only when a run is available; otherwise a clear state. */
export function DataGate({ children }: { children: ReactNode }) {
  const { run, sourceKind, api, loadError, setSourceKind, analytics, shared } = useSession()
  if (run) {
    const problem = sourceKind === 'api' ? (analytics.status === 'error' ? `Analytics: ${analytics.error}` : shared.boardError ? `Staff board: ${shared.boardError}` : null) : null
    return (
      <>
        {problem && (
          <Alert variant="destructive" data-testid="api-problem">
            <AlertTriangle />
            <AlertTitle>The API did not answer as expected</AlertTitle>
            <AlertDescription>
              <p>{problem}. Figures from the API are hidden until it answers again; nothing is filled in from samples.</p>
              <Button
                size="sm"
                variant="outline"
                className="mt-2"
                onClick={() => {
                  analytics.refresh()
                  shared.refresh()
                }}
              >
                <RefreshCw data-icon="inline-start" />
                Retry
              </Button>
            </AlertDescription>
          </Alert>
        )}
        {children}
      </>
    )
  }

  if (loadError) {
    const offline = sourceKind === 'api' && /not reachable/.test(loadError)
    return (
      <Empty className="border border-dashed bg-card" data-testid="data-error">
        <EmptyHeader>
          <EmptyMedia variant="icon">{offline ? <CloudOff /> : <AlertTriangle />}</EmptyMedia>
          <EmptyTitle>{offline ? 'Backend API is offline' : 'This data could not be read'}</EmptyTitle>
          <EmptyDescription>{loadError}</EmptyDescription>
        </EmptyHeader>
        <EmptyContent className="flex-row justify-center">
          {sourceKind === 'api' && (
            <Button size="lg" onClick={api.retry}>
              <RefreshCw data-icon="inline-start" />
              Try again
            </Button>
          )}
          <Button size="lg" variant="outline" onClick={() => setSourceKind('sample')}>
            Open the sample shift
          </Button>
        </EmptyContent>
        <p className="text-xs text-muted-foreground">Sample data is never shown in place of API data without your choice.</p>
      </Empty>
    )
  }

  if (sourceKind === 'api' && api.runsStatus === 'ready' && api.runs.length === 0) {
    return (
      <Empty className="border border-dashed bg-card" data-testid="data-empty">
        <EmptyHeader>
          <EmptyMedia variant="icon">
            <Database />
          </EmptyMedia>
          <EmptyTitle>No runs yet</EmptyTitle>
          <EmptyDescription>The API is reachable but has no runs. Import events with the backend CLI, then reload.</EmptyDescription>
        </EmptyHeader>
        <EmptyContent>
          <Button size="lg" onClick={api.retry}>
            <RefreshCw data-icon="inline-start" />
            Reload
          </Button>
        </EmptyContent>
      </Empty>
    )
  }

  if (sourceKind === 'api' && api.eventsStatus === 'ready' && !api.cameraId) {
    return (
      <Empty className="border border-dashed bg-card" data-testid="data-empty">
        <EmptyHeader>
          <EmptyTitle>This run has no events</EmptyTitle>
          <EmptyDescription>Choose another run or import events for run {api.runId}.</EmptyDescription>
        </EmptyHeader>
      </Empty>
    )
  }

  return (
    <div className="flex flex-col gap-4" data-testid="data-loading" aria-busy="true" aria-label="Loading data">
      <Skeleton className="h-24 w-full rounded-2xl" />
      <div className="grid gap-4 lg:grid-cols-[2fr_3fr]">
        <Skeleton className="h-80 rounded-2xl" />
        <Skeleton className="h-80 rounded-2xl" />
      </div>
    </div>
  )
}

export function Diagnostics() {
  const { projection, sourceKind, analytics } = useSession()
  if (sourceKind === 'api') {
    const items = analytics.snapshot?.overview.diagnostics ?? []
    if (items.length === 0) return null
    return (
      <details className="group rounded-xl border bg-card px-4 py-2.5 text-sm" data-testid="diagnostics">
        <summary className="flex cursor-pointer list-none items-center gap-2 font-semibold text-check">
          <TriangleAlert aria-hidden="true" className="size-4" />
          {items.length} data {items.length === 1 ? 'note' : 'notes'} from the API: producer values kept as received
        </summary>
        <ul className="mt-2 flex flex-col gap-1.5 text-muted-foreground">
          {items.map((d) => (
            <li key={`${d.code}-${d.event_ids.join(',')}`} className="flex gap-2">
              <span className="shrink-0 font-semibold">{d.table_id ?? d.camera_id ?? ''}</span>
              <span>{d.detail}</span>
            </li>
          ))}
        </ul>
      </details>
    )
  }
  if (!projection || projection.diagnostics.length === 0) return null
  return (
    <details className="group rounded-xl border bg-card px-4 py-2.5 text-sm" data-testid="diagnostics">
      <summary className="flex cursor-pointer list-none items-center gap-2 font-semibold text-check">
        <TriangleAlert aria-hidden="true" className="size-4" />
        {projection.diagnostics.length} data {projection.diagnostics.length === 1 ? 'note' : 'notes'}: supplied values kept as received
      </summary>
      <ul className="mt-2 flex flex-col gap-1.5 text-muted-foreground">
        {projection.diagnostics.map((d) => (
          <li key={`${d.eventId}-${d.code}`} className="flex gap-2">
            <span className="tnum shrink-0 font-semibold">{clockLabel(d.tsMs)}</span>
            <span>{d.message}</span>
          </li>
        ))}
      </ul>
    </details>
  )
}

export function OfflineNotice({ text }: { text: string }) {
  return (
    <Alert>
      <CloudOff />
      <AlertTitle>Offline</AlertTitle>
      <AlertDescription>{text}</AlertDescription>
    </Alert>
  )
}
