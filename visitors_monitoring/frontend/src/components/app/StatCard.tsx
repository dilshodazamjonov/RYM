import type { ReactNode } from 'react'
import { cn } from '@/lib/utils'

/** One figure in a KPI row. Unavailable values show a reason, never a zero. */
export function StatCard({
  icon: Icon,
  title,
  value,
  caption,
  note,
  tone = 'default',
  testId,
}: {
  icon: React.ComponentType<{ className?: string; 'aria-hidden'?: boolean }>
  title: string
  value: ReactNode
  caption?: ReactNode
  note?: ReactNode
  tone?: 'default' | 'check' | 'unavailable' | 'diagnostic'
  testId?: string
}) {
  return (
    <div className="flex min-w-0 flex-col gap-1 px-5 py-4 lg:px-6" data-testid={testId}>
      <h3 className="flex items-center gap-2 text-[14px] font-semibold text-muted-foreground">
        <Icon aria-hidden={true} className="size-[18px] text-brand" />
        {title}
      </h3>
      <p
        className={cn(
          'tnum text-[34px] leading-tight font-bold tracking-[-0.04em]',
          tone === 'check' && 'text-check',
          tone === 'unavailable' && 'text-[26px] text-unknown',
          tone === 'diagnostic' && 'text-unknown',
        )}
      >
        {value}
      </p>
      {caption && <p className="text-[13px] text-muted-foreground">{caption}</p>}
      {note && <p className="text-xs text-muted-foreground">{note}</p>}
    </div>
  )
}

export function StatRow({ children, label }: { children: ReactNode; label: string }) {
  return (
    <section aria-label={label} className="grid grid-cols-2 divide-x divide-y overflow-hidden rounded-2xl border bg-card lg:grid-cols-4 lg:divide-y-0">
      {children}
    </section>
  )
}
