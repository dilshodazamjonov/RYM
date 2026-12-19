import { Check, Clock3, DoorOpen, Info, Armchair } from 'lucide-react'
import { cn } from '@/lib/utils'
import type { Metric } from '@/domain/metrics'
import { clockLabel } from '@/domain/format'
import { useSession } from '@/state/session'

function SourceNote({ metric, atMs, snapshotAsOfMs }: { metric: Metric; atMs: number; snapshotAsOfMs: number | null | undefined }) {
  if (metric.status === 'unavailable') return null
  const text =
    metric.provenance === 'illustrative'
      ? 'Illustrative shift data'
      : metric.provenance === 'api'
        ? `Backend API at ${clockLabel(snapshotAsOfMs ?? 0)}`
        : `From events up to ${clockLabel(atMs)}`
  return <span className="text-xs text-muted-foreground">{text}</span>
}

function Kpi({
  icon: Icon,
  title,
  metric,
  atMs,
  compact,
  snapshotAsOfMs,
}: {
  icon: typeof Check
  title: string
  metric: Metric
  atMs: number
  compact?: boolean
  snapshotAsOfMs?: number | null
}) {
  return (
    <div className={cn('flex min-w-0 flex-col gap-1', compact ? 'p-3.5' : 'px-5 py-4 lg:px-6')} data-testid={`kpi-${title}`}>
      <h3 className="flex items-center gap-2 text-[14px] font-semibold text-muted-foreground">
        <Icon aria-hidden="true" className="size-[18px] text-brand" />
        {title}
      </h3>
      {metric.status === 'unavailable' ? (
        <>
          <p className={cn('font-bold tracking-[-0.03em] text-unknown', compact ? 'text-[22px]' : 'text-[28px]')}>Unavailable</p>
          <p className="flex items-start gap-1.5 text-[13px] text-muted-foreground">
            <Info aria-hidden="true" className="mt-0.5 size-3.5 shrink-0" />
            {metric.reason}
          </p>
        </>
      ) : (
        <>
          <p className={cn('tnum font-bold tracking-[-0.04em]', compact ? 'text-[26px]' : 'text-[34px] leading-tight')}>
            {metric.value}
          </p>
          <p className="text-[13px] text-muted-foreground">{metric.caption}</p>
          {!compact && <SourceNote metric={metric} atMs={atMs} snapshotAsOfMs={snapshotAsOfMs} />}
        </>
      )}
    </div>
  )
}

export function KpiStrip({ compact = false, className }: { compact?: boolean; className?: string }) {
  const { metrics, projection } = useSession()
  if (!metrics || !projection) return null
  const atMs = projection.atMs
  const items = [
    { icon: DoorOpen, title: 'Confirmed entries', metric: metrics.entries },
    { icon: Clock3, title: 'Mean queue wait', metric: metrics.queueWait },
    { icon: Armchair, title: 'Occupied now', metric: metrics.occupied },
    { icon: Check, title: 'Mean time to clear', metric: metrics.timeToClear },
  ]
  return (
    <section
      aria-label="Key figures"
      className={cn(
        'grid overflow-hidden rounded-2xl border bg-card',
        compact ? 'grid-cols-2 divide-x divide-y' : 'grid-cols-2 divide-x divide-y lg:grid-cols-4 lg:divide-y-0',
        className,
      )}
    >
      <h2 className="sr-only">Key figures</h2>
      {items.map((k) => (
        <Kpi key={k.title} {...k} atMs={atMs} compact={compact} snapshotAsOfMs={metrics.snapshotAsOfMs} />
      ))}
    </section>
  )
}
