import { cn } from '@/lib/utils'
import { isDismissal, type OperationalEvent } from '@/domain/events'
import { clockLabel, reasonLabel, STATE_LABEL, tableName } from '@/domain/format'
import { useSession } from '@/state/session'

function describe(e: OperationalEvent): { text: string; tone: 'check' | 'good' | 'unknown' | 'plain' } {
  switch (e.type) {
    case 'table_state':
      return {
        text: `${tableName(e.table_id)}: ${STATE_LABEL[e.state].toLowerCase()}${e.reason ? ` (${reasonLabel(e.reason)?.toLowerCase()})` : ''}`,
        tone: e.state === 'dirty' ? 'check' : e.state === 'unknown' ? 'unknown' : 'plain',
      }
    case 'cleaning_opened':
      return { text: `${tableName(e.table_id)}: cleaning request opened`, tone: 'check' }
    case 'cleaning_resolved':
      return isDismissal(e)
        ? { text: `${tableName(e.table_id)}: monitoring disabled, request closed without cleaning`, tone: 'unknown' }
        : { text: `${tableName(e.table_id)}: camera confirmed clear`, tone: 'good' }
    case 'cleaning_dismissed':
      return { text: `${tableName(e.table_id)}: monitoring disabled, request closed without cleaning`, tone: 'unknown' }
    case 'review_needed':
      return { text: `${tableName(e.table_id)}: guests sat before clearing, needs review`, tone: 'unknown' }
    case 'potential_location_issue':
      return { text: `${tableName(e.table_id)}: location review suggested`, tone: 'unknown' }
    case 'entered':
      return { text: 'Entry at door', tone: 'good' }
    case 'exited':
      return { text: 'Exit, low confidence', tone: 'plain' }
    case 'cashier_visited':
      return { text: 'Counter visit', tone: 'plain' }
    case 'track_lost':
      return { text: 'Tracking lost, not an exit', tone: 'unknown' }
  }
}

/** Events applied up to the playhead, newest first. Filters to one table if given. */
export function EventLog({ tableId, limit = 6, className }: { tableId?: string | null; limit?: number; className?: string }) {
  const { run, projection } = useSession()
  if (!run || !projection) return null
  const applied = run.timeline.events.slice(0, projection.appliedCount)
  const filtered = tableId ? applied.filter((e) => 'table_id' in e && e.table_id === tableId) : applied
  const items = filtered.slice(-limit).reverse()
  return (
    <section aria-labelledby="event-log-title" className={cn('flex flex-col gap-2', className)}>
      <h3 id="event-log-title" className="text-[14px] font-semibold text-muted-foreground">
        Event history{tableId ? ` · ${tableName(tableId)}` : ''}
      </h3>
      {items.length === 0 ? (
        <p className="text-sm text-muted-foreground">No events yet at {clockLabel(projection.atMs)}.</p>
      ) : (
        <ol className="flex flex-col" data-testid="event-log">
          {items.map((e) => {
            const d = describe(e)
            return (
              <li key={e.event_id} className="flex items-baseline gap-3 border-b border-dashed py-1.5 text-[14px] last:border-0">
                <span
                  aria-hidden="true"
                  className={cn(
                    'size-2 shrink-0 translate-y-[-1px] rounded-full',
                    d.tone === 'check' ? 'bg-check-edge' : d.tone === 'good' ? 'bg-brand' : d.tone === 'unknown' ? 'bg-unknown-edge' : 'bg-input',
                  )}
                />
                <span className="min-w-0 flex-1 truncate">{d.text}</span>
                <span className="tnum shrink-0 font-semibold text-muted-foreground">{clockLabel(e.ts_ms)}</span>
              </li>
            )
          })}
        </ol>
      )}
    </section>
  )
}
