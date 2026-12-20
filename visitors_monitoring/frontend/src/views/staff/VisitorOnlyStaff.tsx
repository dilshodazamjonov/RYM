/**
 * Floor tasks on a recording without table monitoring (Stage 8F): an operational 40/60 layout
 * straight away. Left, the task panel (no open requests) with "Start shift replay"; right, the
 * dining-hall floor plan.
 */
import { Button } from '@/components/ui/button'
import { Spinner } from '@/components/ui/spinner'
import { FloorSchematic } from '@/components/app/FloorSchematic'
import { RESTAURANT } from '@/config/restaurant'
import { DemoErrorBox } from '@/demo/DemoChrome'
import { useCleaningDemo } from '@/demo/DemoProvider'

export function VisitorOnlyStaff() {
  const demo = useCleaningDemo()
  const starting = demo.phase === 'starting' || demo.phase === 'switching'
  return (
    <div className="grid min-h-0 gap-4 lg:grid-cols-[minmax(360px,2fr)_3fr]" data-testid="visitor-only">
      <section aria-label="Task queue" className="flex flex-col gap-4 rounded-2xl border bg-card p-5">
        <p className="rounded-xl border border-dashed px-4 py-8 text-center text-[16px] font-semibold text-good" data-testid="all-clear">
          All tables are taken care of.
        </p>
        {RESTAURANT.features.shiftReplay && (
          <Button size="lg" variant="outline" className="self-start" onClick={demo.start} disabled={starting} data-testid="start-cleaning-demo">
            {starting && <Spinner data-icon="inline-start" />}
            {starting ? 'Starting…' : 'Start shift replay'}
          </Button>
        )}
        {demo.error && <DemoErrorBox error={demo.error} onRetry={demo.start} />}
      </section>
      <div className="aspect-video min-h-0 overflow-hidden rounded-2xl border lg:aspect-auto lg:min-h-[420px]">
        <FloorSchematic />
      </div>
    </div>
  )
}
