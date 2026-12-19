import { cn } from '@/lib/utils'
import type { IncidentView } from '@/domain/projection'
import { cleaningSteps, type StepState } from './cleaningSteps'

const DOT: Record<StepState, string> = {
  done: 'bg-good border-good',
  current: 'bg-card border-progress ring-[3px] ring-progress/25',
  pending: 'bg-card border-unknown-edge',
  warn: 'bg-check border-check',
  muted: 'bg-muted border-unknown-edge',
}

/** Six-step cleaning timeline of one task; staff completion and camera verification stay separate steps. */
export function CleaningSteps({ incident, atMs, me, className }: { incident: IncidentView; atMs: number; me?: string | null; className?: string }) {
  const steps = cleaningSteps(incident, atMs, me ?? null)
  return (
    <ol className={cn('flex flex-col', className)} aria-label="Cleaning steps" data-testid="workflow-steps">
      {steps.map((s, i) => (
        <li key={s.key} className="relative flex gap-3 pb-2.5 last:pb-0" data-step={s.key} data-state={s.state}>
          {i < steps.length - 1 && <span aria-hidden="true" className="absolute top-4 left-[6px] h-[calc(100%-12px)] w-0.5 bg-border" />}
          <span aria-hidden="true" className={cn('relative mt-1 size-3.5 shrink-0 rounded-full border-2', DOT[s.state])} />
          <span className="flex min-w-0 flex-1 flex-wrap items-baseline justify-between gap-x-3 text-[13px]">
            <span className={cn('font-semibold', s.state === 'warn' && 'text-check', s.state === 'muted' && 'text-muted-foreground')}>{s.label}</span>
            <span className={cn('tnum text-muted-foreground', s.state === 'warn' && 'font-semibold text-check')}>
              {s.detail}
              <span className="ml-1.5 text-[11px] tracking-wide uppercase opacity-70">{s.source}</span>
            </span>
          </span>
        </li>
      ))}
    </ol>
  )
}
