import { AlarmClock, Armchair, BellRing, Sparkles } from 'lucide-react'
import { SeatingUse } from '@/components/app/SeatingUse'
import { StatCard, StatRow } from '@/components/app/StatCard'
import { WorkflowPanel } from '@/components/app/WorkflowPanel'
import { clockLabel, durationLabel, tableName } from '@/domain/format'
import { useSession } from '@/state/session'

function mean(values: number[]): number | null {
  return values.length ? values.reduce((a, b) => a + b, 0) / values.length : null
}

/** Table-sample manager view from the API snapshot at (or before) the chosen instant. */
export function HallSummary() {
  const { analytics, run } = useSession()
  const snap = analytics.snapshot
  if (!run) return null
  if (!snap) {
    return (
      <p className="rounded-2xl border bg-card p-5 text-sm text-muted-foreground" role="status">
        {analytics.error ? `Backend analytics failed: ${analytics.error}` : 'Loading the summary from the API…'}
      </p>
    )
  }
  const at = clockLabel(snap.asOfMs)
  const cleaning = snap.overview.cleaning
  const resolved = snap.incidents.incidents.filter((i) => i.status === 'resolved')
  const dirtyToRes = mean(resolved.map((i) => i.dirty_to_resolution_ms).filter((v): v is number => v !== null))
  const a2r = cleaning.alert_to_resolution
  const oldest = cleaning.oldest_active_incident
  const occupancy = snap.tables.tables.map((t) => ({ id: t.table_id, pct: t.utilization.occupancy_pct }))
  return (
    <>
      <StatRow label="Cleaning and occupancy figures">
        <StatCard
          testId="kpi-unresolved"
          icon={BellRing}
          title="Unresolved requests"
          value={cleaning.active_incidents}
          tone={cleaning.active_incidents ? 'check' : 'default'}
          caption={oldest ? `${tableName(oldest.table_id)} · ${clockLabel(oldest.elapsed_since_open_ms)} since alert` : `None open at ${at}`}
        />
        <StatCard
          testId="kpi-alert-to-resolution"
          icon={AlarmClock}
          title="Alert to resolution"
          value={a2r.mean_ms === null ? '—' : durationLabel(a2r.mean_ms)}
          caption={a2r.count ? `${a2r.count} resolved request${a2r.count === 1 ? '' : 's'}` : `No request resolved by ${at}`}
          note="From the cleaning request to camera-confirmed clear. Not hands-on cleaning time."
        />
        <StatCard
          testId="kpi-dirty-to-resolution"
          icon={Sparkles}
          title="Dirty to resolution"
          value={dirtyToRes === null ? '—' : durationLabel(dirtyToRes)}
          caption={resolved.length ? 'How long the table looked uncleared' : `No request resolved by ${at}`}
          note="From the dirty state to camera-confirmed clear. Not hands-on cleaning time."
        />
        <StatCard
          testId="kpi-occupancy"
          icon={Armchair}
          title="Observed occupancy"
          value={
            <span className="flex flex-wrap gap-x-3 text-[20px] leading-tight">
              {occupancy.map((o) => (
                <span key={o.id}>
                  <span className="text-muted-foreground">{o.id}</span> {o.pct === null ? '—' : `${o.pct}%`}
                </span>
              ))}
            </span>
          }
          caption="Share of reliably observed time; unknown time excluded"
        />
      </StatRow>
      <WorkflowPanel />
      <div className="grid gap-4 lg:grid-cols-[6fr_5fr] [&>*]:min-w-0">
        <section aria-labelledby="requests-title" className="flex flex-col gap-3 rounded-2xl border bg-card p-5">
          <h2 id="requests-title" className="text-[21px] font-bold tracking-[-0.02em]">
            Cleaning requests
          </h2>
          {snap.incidents.incidents.length === 0 ? (
            <p className="text-sm text-muted-foreground">No cleaning request has opened by {at}.</p>
          ) : (
            <ul className="flex flex-col divide-y" data-testid="request-list">
              {snap.incidents.incidents.map((i) => (
                <li key={i.incident_id} className="grid gap-1 py-3 sm:grid-cols-[1fr_auto]">
                  <div>
                    <p className="font-semibold">
                      {tableName(i.table_id)} ·{' '}
                      <span className={i.status === 'resolved' ? 'text-good' : 'text-check'}>
                        {i.status === 'resolved' ? 'cleared, camera confirmed' : i.status === 'review' ? 'in review' : 'waiting for clearing'}
                      </span>
                    </p>
                    <p className="text-sm text-muted-foreground">
                      Alert at {clockLabel(i.opened_at_ms ?? 0)}
                      {i.resolved_at_ms !== null ? ` · resolved at ${clockLabel(i.resolved_at_ms)}` : ''}
                    </p>
                  </div>
                  <dl className="tnum grid grid-cols-[auto_auto] gap-x-3 text-sm sm:text-right">
                    {i.status === 'resolved' ? (
                      <>
                        <dt className="text-muted-foreground">Alert → resolution</dt>
                        <dd className="font-semibold">{durationLabel(i.alert_to_resolution_ms ?? 0)}</dd>
                        <dt className="text-muted-foreground">Dirty → resolution</dt>
                        <dd className="font-semibold">{i.dirty_to_resolution_ms === null ? '—' : durationLabel(i.dirty_to_resolution_ms)}</dd>
                      </>
                    ) : (
                      <>
                        <dt className="text-muted-foreground">Since alert</dt>
                        <dd className="font-semibold">{clockLabel(i.elapsed_since_open_ms ?? 0)}</dd>
                      </>
                    )}
                  </dl>
                  {i.diagnostic_codes.length > 0 && (
                    <p className="text-xs text-muted-foreground sm:col-span-2">
                      Producer durations differ from the timestamps; both are kept (see Details).
                    </p>
                  )}
                </li>
              ))}
            </ul>
          )}
        </section>
        <SeatingUse />
      </div>
    </>
  )
}
