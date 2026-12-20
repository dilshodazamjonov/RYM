/**
 * Floor tasks during the shift replay (Stage 8B.2, simplified in 8F for an employee): the task
 * queue on the left (40 %), the dining-hall floor plan on the right (60 %). No figures, timelines,
 * session controls or playback here: figures live in Manager, session controls in Details and
 * playback in Replay. The guided cues and the shared session work exactly as before.
 */
import { CheckCheck, LogOut } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { DataGate } from '@/components/app/DataState'
import { ShiftStage } from '@/components/app/ShiftStage'
import { TaskQueue } from '@/components/app/TaskQueue'
import { DemoErrorBox } from '@/demo/DemoChrome'
import { useCleaningDemo } from '@/demo/DemoProvider'
import { clockLabel, tableName } from '@/domain/format'
import { useSession } from '@/state/session'

/**
 * The guided state, kept for assistive technology and the shared-session checks; visible only as a
 * brief confirmation once the request is marked cleaned.
 */
function Status() {
  const demo = useCleaningDemo()
  const g = demo.guide
  const done = g?.step === 'completed' ? demo.focus.incident : undefined
  return (
    <section
      data-testid="demo-guide"
      data-step={g?.step ?? 'loading'}
      data-paused={g?.paused ?? ''}
      data-session={demo.sessionId ?? ''}
      aria-live="polite"
      className={done ? 'flex items-center gap-2 rounded-xl border border-good-edge/60 bg-good-soft/70 px-4 py-3 text-[15px] font-semibold text-good' : 'sr-only'}
    >
      {done ? (
        <>
          <CheckCheck aria-hidden="true" className="size-4 shrink-0" />
          <span data-testid="demo-confirmation">
            {tableName(done.tableId)} is clean · {clockLabel(done.completedAtMs ?? 0)}
          </span>
        </>
      ) : (
        (g?.title ?? '')
      )}
    </section>
  )
}

export function CleaningDemoView() {
  const demo = useCleaningDemo()
  const { clock } = useSession()
  return (
    <main
      className="mx-auto flex w-full max-w-[1720px] flex-col gap-3 px-4 py-3 sm:px-6 lg:h-[calc(100dvh-64px)] lg:px-8 lg:py-4"
      data-testid="cleaning-demo"
      data-at={clock.atMs}
      data-playing={clock.playing || undefined}
      data-speed={clock.speed}
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-[28px] leading-tight font-bold tracking-[-0.04em] sm:text-[32px]">Floor tasks</h1>
        <Button variant="ghost" size="sm" className="text-muted-foreground" onClick={demo.leave} data-testid="demo-back">
          <LogOut data-icon="inline-start" />
          End shift replay
        </Button>
      </div>
      <DataGate>
        <div className="grid min-h-0 flex-1 gap-3 [grid-template-areas:'stage'_'left'] lg:grid-cols-[minmax(360px,2fr)_3fr] lg:gap-4 lg:[grid-template-areas:'left_stage']">
          <div className="flex min-h-0 min-w-0 flex-col gap-3 [grid-area:left] lg:overflow-y-auto lg:pr-1">
            <Status />
            <section aria-label="Task queue" className="rounded-2xl border bg-card p-4">
              <TaskQueue compact simple tab={demo.tab} onTabChange={demo.setTab} />
            </section>
            {demo.error && <DemoErrorBox error={demo.error} onRetry={demo.runAgain} />}
          </div>
          <div className="aspect-[1000/700] min-h-0 min-w-0 overflow-hidden rounded-2xl border bg-card [grid-area:stage] lg:aspect-auto" data-testid="demo-stage">
            <ShiftStage />
          </div>
        </div>
      </DataGate>
    </main>
  )
}
