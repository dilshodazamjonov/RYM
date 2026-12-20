import { lazy, Suspense, useEffect, useMemo, type ReactNode } from 'react'
import { Armchair, BellRing, CheckCheck, ConciergeBell, DoorOpen, FlaskConical, Hand, Lightbulb, Map as MapIcon, Timer, TriangleAlert } from 'lucide-react'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { CleaningRequests } from '@/components/app/CleaningRequests'
import { IllustrativeNotice } from '@/components/app/IllustrativeNotice'
import { StatCard } from '@/components/app/StatCard'
import { ActivityList } from '@/components/app/VisitorActivity'
import { WorkflowPanel } from '@/components/app/WorkflowPanel'
import { useWorkflowFigures } from '@/components/app/useWorkflowFigures'
import { cameraAt, type TableSnapshot } from '@/data/api/analytics'
import { catalogEntry } from '@/data/api/catalog'
import { useHeatmap } from '@/data/api/useHeatmap'
import { layoutFor } from '@/data/layouts/g421'
import { isVisitorEvent } from '@/domain/events'
import { clockLabel, durationLabel, tableName } from '@/domain/format'
import {
  averageTableStay,
  customerTrend,
  intervalLabel,
  occupancy,
  overviewInsights,
  tableTrend,
  type Insight,
  type OpenRequest,
  type Trend,
} from '@/domain/overview'
import { zoneRows, type ZoneRow } from '@/domain/zoneTraffic'
import { cn } from '@/lib/utils'
import { setDetailsNote } from '@/state/presentation'
import { useSession } from '@/state/session'
import { StaffPerformance } from './StaffPerformance'

// ECharts is only needed for the trend; load it on demand to keep the first load small.
const TrendChart = lazy(() => import('./TrendChart'))
const SERIES_DOT: Record<string, string> = { Entries: 'bg-brand', 'Counter visits': 'bg-check-edge', 'Occupied tables': 'bg-progress' }

const NOOP = () => {}
const NO_TABLES: TableSnapshot[] = []

interface Kpi {
  id: string
  icon: typeof DoorOpen
  title: string
  value: ReactNode
  caption: string
  tone?: 'default' | 'check' | 'unavailable'
}

/** KPI cards in one bordered strip; columns follow the number of cards so no slot stays empty. */
function KpiStrip({ items }: { items: Kpi[] }) {
  const n = items.length
  const cols = n <= 1 ? 'lg:grid-cols-1' : n === 2 ? 'lg:grid-cols-2' : n === 3 ? 'lg:grid-cols-3' : n === 4 || n >= 7 ? 'lg:grid-cols-4' : 'lg:grid-cols-3'
  return (
    <section aria-label="Key figures" className={cn('grid grid-cols-2 gap-px overflow-hidden rounded-2xl border bg-border', cols)} data-testid="overview-kpis">
      {items.map((k, i) => (
        <div key={k.id} className={cn('bg-card', n % 2 === 1 && i === n - 1 && 'col-span-2 lg:col-span-1')}>
          <StatCard testId={`kpi-${k.id}`} icon={k.icon} title={k.title} value={k.value} caption={k.caption} tone={k.tone ?? 'default'} />
        </div>
      ))}
    </section>
  )
}

function TrendCard({ title, trend, atEnd, note }: { title: string; trend: Trend; atEnd?: boolean; note: string }) {
  const busy = trend.busiest === null ? null : trend.points[trend.busiest]!
  const unit = trend.bucketMs >= 60_000 ? `${trend.bucketMs / 60_000}-minute` : `${trend.bucketMs / 1000}-second`
  return (
    <section aria-labelledby="trend-title" className="flex min-w-0 flex-col gap-3 rounded-2xl border bg-card p-5" data-testid="trend-card">
      <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-2">
        <div>
          <h2 id="trend-title" className="text-[19px] font-bold tracking-[-0.02em]">
            {title}
          </h2>
          <p className="text-[13px] text-muted-foreground">
            {unit} intervals · {note}
          </p>
        </div>
        <ul className="flex flex-wrap gap-x-4 gap-y-1 text-[13px] font-semibold" aria-label="Legend">
          {trend.series.map((s) => (
            <li key={s} className="flex items-center gap-1.5">
              <span aria-hidden="true" className={cn('size-2.5 rounded-full', SERIES_DOT[s])} />
              {s}
            </li>
          ))}
        </ul>
      </div>
      <p className="tnum text-[14px]" data-testid="busiest-interval">
        {busy ? (
          <>
            <span className="text-muted-foreground">{atEnd ? 'Peak' : 'Busiest recorded interval'}</span>{' '}
            <span className="font-bold">{atEnd ? clockLabel(busy.endMs) : intervalLabel(busy.startMs, busy.endMs)}</span>
            <span className="text-muted-foreground">
              {' · '}
              {trend.series
                .map((s, k) => [s, busy.values[k]!] as const)
                .filter(([, v]) => v > 0)
                .map(([s, v]) => `${v} ${s.toLowerCase()}`)
                .join(' · ')}
            </span>
          </>
        ) : (
          <span className="text-muted-foreground">No activity recorded yet.</span>
        )}
      </p>
      <Suspense fallback={<Skeleton className="h-[250px] rounded-xl" />}>
        <TrendChart trend={trend} atEnd={atEnd} label={`${title} per ${unit} interval`} />
      </Suspense>
    </section>
  )
}

/** Where visitors spent time: the Floor analytics ranking in brief (same zone rows and figures). */
function AreaSummary({ rows, loading }: { rows: ZoneRow[]; loading: boolean }) {
  const sorted = [...rows].sort((a, b) => b.dwellMs - a.dwellMs || a.label.localeCompare(b.label))
  const max = Math.max(0, ...rows.map((r) => r.dwellMs))
  return (
    <section aria-labelledby="areas-title" className="flex min-w-0 flex-col gap-3 rounded-2xl border bg-card p-5" data-testid="area-summary">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 id="areas-title" className="text-[19px] font-bold tracking-[-0.02em]">
          Where visitors spent time
        </h2>
        <p className="text-[13px] text-muted-foreground">Observed time by area</p>
      </div>
      {loading ? (
        <Skeleton className="h-40 rounded-xl" />
      ) : sorted.length === 0 ? (
        <p className="text-sm text-muted-foreground">Area figures are not available for this camera.</p>
      ) : (
        <ul className="flex flex-1 flex-col justify-center gap-4">
          {sorted.map((r) => (
            <li key={r.zoneId} className="grid grid-cols-[minmax(0,1fr)_auto] gap-x-3 gap-y-1" data-testid={`area-${r.zoneId}`} data-dwell-ms={r.dwellMs} data-visits={r.visits}>
              <p className="min-w-0 truncate text-[14px] font-semibold">{r.label}</p>
              <p className="tnum text-right text-[14px]">
                <span className="font-bold">{durationLabel(r.dwellMs)}</span>
                <span className="text-muted-foreground"> · {r.visits} visits</span>
                {r.coverage === 'partial' && <span className="ml-1 text-xs text-muted-foreground">partly seen</span>}
              </p>
              <span className="col-span-2 h-2 overflow-hidden rounded-full bg-muted" aria-hidden="true">
                <span className="block h-full rounded-full bg-brand" style={{ width: `${max > 0 ? (r.dwellMs / max) * 100 : 0}%` }} />
              </span>
            </li>
          ))}
        </ul>
      )}
      <Button variant="outline" size="sm" className="mt-auto self-start" asChild>
        <a href="#/floor">
          <MapIcon data-icon="inline-start" />
          Open floor analytics
        </a>
      </Button>
    </section>
  )
}

const INSIGHT_TONE: Record<Insight['tone'], { icon: typeof Lightbulb; className: string }> = {
  attention: { icon: TriangleAlert, className: 'text-check' },
  good: { icon: CheckCheck, className: 'text-good' },
  info: { icon: Lightbulb, className: 'text-brand' },
}

function Insights({ items }: { items: Insight[] }) {
  return (
    <section aria-labelledby="insights-title" className="flex min-w-0 flex-col gap-2 rounded-2xl border bg-card p-5" data-testid="insights">
      <h2 id="insights-title" className="text-[19px] font-bold tracking-[-0.02em]">
        Operational insights
      </h2>
      {items.length === 0 ? (
        <p className="text-sm text-muted-foreground">Nothing to report yet.</p>
      ) : (
        <ul className="flex flex-col divide-y">
          {items.map((i) => {
            const { icon: Icon, className } = INSIGHT_TONE[i.tone]
            return (
              <li key={i.id} className="flex items-start gap-3 py-2.5 text-[15px]" data-testid="insight" data-insight={i.id} data-tone={i.tone}>
                <Icon aria-hidden="true" className={cn('mt-0.5 size-[18px] shrink-0', className)} />
                <span>{i.text}</span>
              </li>
            )
          })}
        </ul>
      )}
    </section>
  )
}

/**
 * Manager Overview for API runs: key figures, the activity trend beside staff performance (table
 * runs) or the area ranking (café runs), then insights and the latest activity. Everything comes
 * from this run's analytics snapshot at the Manager's instant (the whole recording by default).
 */
export function BusinessOverview() {
  const { analytics, run, shared, summary, cameraVerification, staffMode, projection } = useSession()
  const { figures } = useWorkflowFigures()
  const snap = analytics.snapshot
  const entry = catalogEntry(run?.runId)
  const hasVisitors = run?.timeline.events.some(isVisitorEvent) ?? false
  const cam = snap && run ? cameraAt(snap, run.cameraId, hasVisitors) : undefined
  const heatEnabled = shared.support === 'supported' && cam !== undefined
  const heat = useHeatmap(heatEnabled, run?.runId ?? null, run?.cameraId ?? null, snap?.asOfMs ?? null)
  const layout = layoutFor(entry?.layout, run?.cameraId, heat.heatmap?.coverage.config)
  const rows = useMemo(
    () => (heat.journeys ? zoneRows(heat.journeys, heat.heatmap, layout !== null, cam?.cashier_visit_events ?? null) : []),
    [heat.journeys, heat.heatmap, layout, cam],
  )

  const hasTables = (run?.tables.length ?? 0) > 0
  const unvalidated = entry?.unvalidatedTables === true
  const mvp = !cameraVerification
  const staff = mvp && figures ? figures : null
  const tables = snap?.tables.tables ?? NO_TABLES
  const occ = useMemo(() => occupancy(tables), [tables])
  const stay = useMemo(() => averageTableStay(tables), [tables])
  const until = snap ? snap.asOfMs : null
  const customer = useMemo(() => (snap && cam ? customerTrend(snap.timeseries.buckets, snap.timeseries.bucket_ms, until) : null), [snap, cam, until])
  const tableActivity = useMemo(
    () => (snap && hasTables && !unvalidated && !cam ? tableTrend(snap.timeseries.buckets, snap.timeseries.bucket_ms, until) : null),
    [snap, hasTables, unvalidated, cam, until],
  )

  const open: OpenRequest[] = useMemo(() => {
    if (!snap || !hasTables || unvalidated) return []
    if (staff && staffMode === 'shared' && shared.board) {
      return shared.board.incidents.flatMap((r): OpenRequest[] =>
        r.incident.opened_at_ms === null || (r.staff_status !== 'open_unassigned' && r.staff_status !== 'assigned')
          ? []
          : [{ tableId: r.incident.table_id, state: r.staff_status === 'assigned' ? 'in_progress' : 'waiting', openedAtMs: r.incident.opened_at_ms }],
      )
    }
    if (staff && staffMode === 'local' && projection) {
      return projection.incidents.flatMap((i): OpenRequest[] =>
        i.status === 'open' || i.status === 'acknowledged' ? [{ tableId: i.tableId, state: i.status === 'acknowledged' ? 'in_progress' : 'waiting', openedAtMs: i.openedAtMs }] : [],
      )
    }
    return snap.incidents.incidents.flatMap((i): OpenRequest[] => (i.status === 'open' && i.opened_at_ms !== null ? [{ tableId: i.table_id, state: 'waiting', openedAtMs: i.opened_at_ms }] : []))
  }, [snap, hasTables, unvalidated, staff, staffMode, shared.board, projection])

  const insights = useMemo(
    () =>
      snap
        ? overviewInsights({
            atMs: snap.asOfMs,
            summary,
            customer,
            tables: tableActivity,
            areas: rows.length ? rows.map((r) => ({ label: r.label, dwellMs: r.dwellMs })) : null,
            occupancy: hasTables && !unvalidated ? occ.perTable : null,
            requests:
              hasTables && !unvalidated
                ? { raised: staff ? staff.alertsOpened : snap.overview.cleaning.incidents_total, completed: staff ? staff.completed : null, open }
                : null,
          })
        : [],
    [snap, summary, customer, tableActivity, rows, hasTables, unvalidated, occ, staff, open],
  )

  // Definitions and raw figures live in Details, not on the Overview.
  useEffect(() => {
    if (!run || !snap) {
      setDetailsNote('overview', null)
      return
    }
    setDetailsNote('overview', {
      title: 'Overview figures',
      rows: [
        ['Run', `${run.runId} · camera ${run.cameraId}`],
        ['As of', `${clockLabel(snap.asOfMs)}${summary ? ' (whole recording)' : ' (replay position)'}`],
        ['Intervals', `${snap.timeseries.bucket_ms / 1000} s buckets from the API timeseries`],
        ...(cam ? ([['Exits', `${cam.exits} (low confidence, not shown on the Overview)`]] as [string, string][]) : []),
        ...(hasTables && !unvalidated
          ? ([
              ['Table occupancy', occ.pct === null ? 'Not observed' : `${occ.pct.toFixed(1)}% = occupied ÷ reliably observed time, all tables`],
              ['Average table stay', stay.meanMs === null ? 'No completed stay' : `${durationLabel(stay.meanMs)} over ${stay.count} completed stay${stay.count === 1 ? '' : 's'}`],
            ] as [string, string][])
          : []),
      ],
      lines: [
        'Entries are door crossings, not unique customers. Counter visits are visits to the service counter, not purchases.',
        'The busiest interval has the most entries plus counter visits (table runs: the most occupied tables at the end of an interval). Ties keep the earliest.',
        'Staff times are between the alert and button presses on the replay timeline, not verified cleaning time. A dash means not measured; it is never zero.',
        ...(unvalidated ? ['Camera table inference on this recording is unvalidated: table figures are not shown on the Overview.'] : []),
      ],
    })
  }, [run, snap, summary, cam, hasTables, unvalidated, occ, stay])
  useEffect(() => () => setDetailsNote('overview', null), [])

  if (!run) return null
  if (!snap) {
    return (
      <p className="rounded-2xl border bg-card p-5 text-sm text-muted-foreground" role="status">
        {analytics.error
          ? `${run.tables.length ? 'Backend analytics failed' : 'Live figures could not be loaded'}: ${analytics.error}`
          : run.tables.length
            ? 'Loading the summary from the API…'
            : 'Loading the summary…'}
      </p>
    )
  }

  const at = clockLabel(snap.asOfMs)
  const cleaning = snap.overview.cleaning
  const kpis: Kpi[] = []
  if (cam) {
    kpis.push(
      { id: 'entries', icon: DoorOpen, title: 'Entrance activity', value: cam.entries, caption: `Entries at the ${layout ? 'right entrance' : 'monitored door'} · not unique customers` },
      { id: 'counter', icon: ConciergeBell, title: 'Counter visits', value: cam.cashier_visit_events, caption: 'Visits to the service counter · not purchases' },
    )
  }
  if (hasTables) {
    kpis.push(
      unvalidated
        ? { id: 'occupancy', icon: Armchair, title: 'Table occupancy', value: 'Not validated', tone: 'unavailable', caption: 'Unvalidated camera table inference; diagnostics only in Floor analytics' }
        : {
            id: 'occupancy',
            icon: Armchair,
            title: 'Table occupancy',
            value: occ.pct === null ? '—' : `${Math.round(occ.pct)}%`,
            caption:
              occ.pct === null
                ? 'No reliably observed table time yet'
                : `of observed table time · ${occ.perTable.map((t) => `${t.tableId} ${t.pct === null ? '—' : `${Math.round(t.pct)}%`}`).join(' · ')}`,
          },
    )
    if (!unvalidated) {
      const outstanding = staff ? staff.outstanding : cleaning.active_incidents
      const oldest = cleaning.oldest_active_incident
      kpis.push({
        id: 'outstanding',
        icon: BellRing,
        title: 'Outstanding requests',
        value: outstanding,
        tone: outstanding ? 'check' : 'default',
        caption: staff
          ? `${staff.unassigned} waiting · ${staff.assigned} in progress`
          : oldest
            ? `${tableName(oldest.table_id)} · ${clockLabel(oldest.elapsed_since_open_ms)} since alert`
            : `None open at ${at}`,
      })
      kpis.push({
        id: 'table-stay',
        icon: Timer,
        title: 'Average table stay',
        value: stay.meanMs === null ? '—' : durationLabel(stay.meanMs),
        caption: stay.count ? `Average of ${stay.count} completed stay${stay.count === 1 ? '' : 's'}` : 'No completed stay yet',
      })
      if (staff) {
        kpis.push(
          {
            id: 'response',
            icon: Hand,
            title: 'Average staff response',
            value: staff.alertToClaim.meanMs === null ? '—' : durationLabel(staff.alertToClaim.meanMs),
            caption: staff.alertToClaim.count ? `Alert to “I’ll take it” · ${staff.alertToClaim.count} task${staff.alertToClaim.count === 1 ? '' : 's'}` : 'Not measured yet',
          },
          {
            id: 'completion-time',
            icon: Timer,
            title: 'Average completion time',
            value: staff.alertToCompletion.meanMs === null ? '—' : durationLabel(staff.alertToCompletion.meanMs),
            caption: staff.alertToCompletion.count
              ? `Alert to “Mark as cleaned” · ${staff.alertToCompletion.count} task${staff.alertToCompletion.count === 1 ? '' : 's'}`
              : 'Not measured yet',
          },
          { id: 'completed', icon: CheckCheck, title: 'Completed requests', value: staff.completed, caption: 'Marked cleaned by staff' },
        )
      }
    }
  }
  if (!hasTables && rows.some((r) => r.dwellMs > 0)) {
    const top = [...rows].sort((a, b) => b.dwellMs - a.dwellMs || a.label.localeCompare(b.label))[0]!
    kpis.push({ id: 'top-area', icon: MapIcon, title: 'Most time spent', value: top.label, caption: `${durationLabel(top.dwellMs)} observed in this area` })
  }

  const trendCard = customer ? (
    <TrendCard title="Customer activity" trend={customer} note="entries and counter visits" />
  ) : tableActivity ? (
    <TrendCard title="Table activity" trend={tableActivity} atEnd note="occupied tables at the end of each interval" />
  ) : null
  const side = hasTables ? (
    mvp ? (
      <StaffPerformance apiOutstanding={cleaning.active_incidents} apiRaised={cleaning.incidents_total} />
    ) : null
  ) : cam ? (
    <AreaSummary rows={rows} loading={heatEnabled && heat.status === 'loading' && rows.length === 0} />
  ) : null

  return (
    <>
      {entry?.synthetic && (
        <Alert data-testid="synthetic-notice">
          <FlaskConical />
          <AlertTitle>Synthetic sample · not camera data</AlertTitle>
          <AlertDescription>Scripted visitors for demonstration. No footage and no measured result.</AlertDescription>
        </Alert>
      )}
      <IllustrativeNotice runId={run.runId} />
      {kpis.length > 0 && <KpiStrip items={kpis} />}
      {(trendCard || side) && (
        <div className={cn('grid gap-4 [&>*]:min-w-0', trendCard && side && 'lg:grid-cols-[3fr_2fr]')}>
          {trendCard}
          {side}
        </div>
      )}
      {/* Camera verification on (not the MVP): the full Stage 7 workflow figures. */}
      {hasTables && !mvp && <WorkflowPanel />}
      <div className="grid gap-4 lg:grid-cols-[3fr_2fr] [&>*]:min-w-0">
        <Insights items={insights} />
        {hasTables ? (
          <CleaningRequests />
        ) : cam ? (
          <ActivityList events={run.timeline.events} atMs={snap.asOfMs} focus={null} onFocus={NOOP} camera={null} entryText={layout ? 'Entry at right door' : 'Entry at door'} limit={4} />
        ) : null}
      </div>
    </>
  )
}

