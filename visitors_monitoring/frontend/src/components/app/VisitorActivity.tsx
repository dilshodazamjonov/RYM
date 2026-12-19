import { useState } from 'react'
import { DoorOpen, Film, ShoppingBag } from 'lucide-react'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import type { MediaEntry } from '@/data/api/catalog'
import type { OperationalEvent } from '@/domain/events'
import { recentActivity } from '@/domain/visitorActivity'
import { clockLabel } from '@/domain/format'
import type { Focus } from './CafeMap'

export interface CameraCounts {
  entries: number
  cashier_visit_events: number
}

/** The two visitor figures. Selecting one highlights its area on the map and filters the activity. */
export function VisitorCards({
  cam,
  focus,
  onFocus,
  entranceLabel,
  missingReason,
}: {
  cam: CameraCounts | undefined
  focus: Focus
  onFocus: (f: Focus) => void
  entranceLabel: string
  missingReason: string
}) {
  const cards = [
    { id: 'entries' as const, title: 'Entries', caption: entranceLabel, value: cam?.entries, icon: DoorOpen, testId: 'kpi-entries' },
    { id: 'counter' as const, title: 'Counter visits', caption: 'Includes repeat visits', value: cam?.cashier_visit_events, icon: ShoppingBag, testId: 'kpi-counter' },
  ]
  return (
    <div className="grid grid-cols-2 gap-3">
      {cards.map(({ id, title, caption, value, icon: Icon, testId }) => {
        const on = focus === id
        return (
          <button
            key={id}
            type="button"
            aria-pressed={on}
            onClick={() => onFocus(on ? null : id)}
            className={cn(
              'flex min-w-0 flex-col gap-1 rounded-2xl border bg-card p-4 text-left outline-none transition-colors focus-visible:ring-[3px] focus-visible:ring-ring/50',
              on ? 'border-[#cb5510] ring-2 ring-[#cb5510]/30' : 'hover:bg-muted/60',
            )}
            data-testid={testId}
            data-value={value ?? ''}
          >
            <span className="flex items-center gap-2 text-[15px] font-semibold">
              <Icon aria-hidden="true" className="size-4 shrink-0 text-muted-foreground" />
              {title}
            </span>
            <span className={cn('tnum text-[34px] leading-none font-bold tracking-[-0.03em]', value === undefined && 'text-[20px] text-muted-foreground')}>
              {value ?? 'Unavailable'}
            </span>
            <span className="text-sm text-muted-foreground">{value === undefined ? missingReason : caption}</span>
          </button>
        )
      })}
    </div>
  )
}

/** The latest entries and counter visits, with timestamps; an item may open its recording. */
export function ActivityList({
  events,
  atMs,
  focus,
  onFocus,
  camera,
  onWatch,
  entryText,
  limit = 5,
}: {
  events: readonly OperationalEvent[]
  atMs: number
  focus: Focus
  onFocus: (f: Focus) => void
  camera: MediaEntry | null
  onWatch?: (tsMs: number) => void
  entryText: string
  limit?: number
}) {
  const [all, setAll] = useState(false)
  const items = recentActivity(events, atMs, focus)
  const shown = all ? items : items.slice(0, limit)
  return (
    <section aria-labelledby="activity-title" className="flex min-h-0 flex-col gap-2 rounded-2xl border bg-card p-4" data-testid="activity">
      <div className="flex items-baseline justify-between gap-3">
        <h2 id="activity-title" className="text-[17px] font-bold">
          Recent activity{focus ? ` · ${focus === 'entries' ? 'entries' : 'counter visits'}` : ''}
        </h2>
        {focus && (
          <button type="button" className="text-sm font-semibold text-muted-foreground underline-offset-2 hover:underline" onClick={() => onFocus(null)}>
            Clear filter
          </button>
        )}
      </div>
      {items.length === 0 ? (
        <p className="text-sm text-muted-foreground" data-testid="activity-empty">
          {focus === 'entries' ? 'No entries' : focus === 'counter' ? 'No counter visits' : 'No entries or counter visits'} yet by {clockLabel(atMs)}.
        </p>
      ) : (
        <ol className="flex flex-col" data-testid="activity-list">
          {shown.map((e) => {
            const covered = camera !== null && e.ts_ms >= camera.coverage[0] && e.ts_ms < camera.coverage[1]
            return (
              <li key={e.event_id} className="flex min-h-10 items-center gap-3 border-b border-dashed py-1.5 text-[15px] last:border-0" data-type={e.type} data-ts={e.ts_ms}>
                <span aria-hidden="true" className={cn('size-2 shrink-0 rounded-full', e.type === 'entered' ? 'bg-brand' : 'bg-check-edge')} />
                <span className="min-w-0 flex-1 truncate">{e.type === 'entered' ? entryText : 'Counter visit'}</span>
                <span className="tnum shrink-0 font-semibold text-muted-foreground">{clockLabel(e.ts_ms)}</span>
                {onWatch &&
                  (covered ? (
                    <Button size="sm" variant="outline" className="h-8 shrink-0" onClick={() => onWatch(e.ts_ms)} aria-label={`Watch at ${clockLabel(e.ts_ms)}`}>
                      <Film data-icon="inline-start" />
                      Watch
                    </Button>
                  ) : (
                    <span className="w-[74px] shrink-0 text-right text-xs text-muted-foreground">No video</span>
                  ))}
              </li>
            )
          })}
        </ol>
      )}
      {items.length > limit && (
        <Button variant="ghost" size="sm" className="self-start" onClick={() => setAll((a) => !a)} aria-expanded={all} data-testid="activity-show-all">
          {all ? 'Show latest 5' : `Show all ${items.length}`}
        </Button>
      )}
    </section>
  )
}
