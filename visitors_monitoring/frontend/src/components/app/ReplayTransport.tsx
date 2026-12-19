import { useMemo } from 'react'
import { Pause, Play, RotateCcw } from 'lucide-react'
import { cn } from '@/lib/utils'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Slider } from '@/components/ui/slider'
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group'
import { clockLabel } from '@/domain/format'
import { tableMilestones, type Milestone } from '@/domain/milestones'
import { SPEEDS, type Speed } from '@/replay/clock'
import { useSession } from '@/state/session'

function SpeedControl({ compact }: { compact?: boolean }) {
  const { clock } = useSession()
  return (
    <ToggleGroup
      type="single"
      variant="segment"
      size="segment"
      spacing={1}
      value={String(clock.speed)}
      onValueChange={(v) => v && clock.setSpeed(Number(v) as Speed)}
      aria-label="Playback speed"
      className={cn(compact ? 'w-[176px]' : 'w-full sm:w-[248px] sm:shrink-0')}
    >
      {SPEEDS.map((s) => (
        <ToggleGroupItem key={s} value={String(s)} aria-label={`${s} times speed`} className="tnum">
          {s}×
        </ToggleGroupItem>
      ))}
    </ToggleGroup>
  )
}

function Scrubber({ milestones, showLabels }: { milestones: Milestone[]; showLabels: boolean }) {
  const { clock } = useSession()
  const duration = Math.max(1, clock.durationMs)
  return (
    <div className={cn('relative w-full', showLabels && 'pb-6')}>
      <Slider
        value={[clock.atMs]}
        min={0}
        max={duration}
        step={1000}
        onValueChange={([v]) => v !== undefined && clock.seek(v)}
        aria-label="Replay position"
        aria-valuetext={`${clockLabel(clock.atMs)} of ${clockLabel(duration)}`}
        className="h-11"
      />
      {milestones.map((m) => (
        <span
          key={`${m.atMs}-${m.label}`}
          aria-hidden="true"
          className="pointer-events-none absolute top-[22px] -translate-x-1/2 -translate-y-1/2"
          style={{ left: `${(100 * m.atMs) / duration}%` }}
        >
          <span
            className={cn(
              'block size-2.5 rounded-full border-2 border-card',
              m.tone === 'check' ? 'bg-check-edge' : m.tone === 'good' ? 'bg-brand' : 'bg-unknown-edge',
            )}
          />
          {showLabels && (
            <span className="absolute top-4 left-1/2 -translate-x-1/2 text-xs font-semibold whitespace-nowrap text-muted-foreground">
              {m.label}
            </span>
          )}
        </span>
      ))}
    </div>
  )
}

/** Full transport bar for the replay presentation. */
export function ReplayTransport({ className }: { className?: string }) {
  const { clock, run } = useSession()
  const milestones = useMemo(() => (run ? tableMilestones(run.timeline, run.focusTableId) : []), [run])
  const disabled = !run
  return (
    <section
      aria-label="Replay controls"
      className={cn('flex flex-wrap items-center gap-x-5 gap-y-2 rounded-2xl border bg-card px-4 py-3 sm:flex-nowrap sm:px-5', className)}
    >
      <div className="flex items-center gap-2">
        <Button variant="secondary" size="icon-lg" onClick={clock.restart} disabled={disabled} aria-label="Restart replay">
          <RotateCcw />
        </Button>
        <Button size="icon-lg" onClick={clock.toggle} disabled={disabled} aria-label={clock.playing ? 'Pause' : 'Play'}>
          {clock.playing ? <Pause /> : <Play />}
        </Button>
      </div>
      <p className="tnum flex w-[132px] shrink-0 flex-col text-[17px] font-semibold" aria-live="off" title={run?.durationNote}>
        <span>
          {clockLabel(clock.atMs)} <span className="font-normal text-muted-foreground">/ {clockLabel(clock.durationMs)}</span>
        </span>
        {run?.timelineLabel && (
          <span className="text-xs font-normal text-muted-foreground" data-testid="timeline-label">
            {run.timelineLabel}
          </span>
        )}
      </p>
      <div className="order-last w-full sm:order-none sm:flex-1">
        <Scrubber milestones={milestones} showLabels />
      </div>
      <SpeedControl />
    </section>
  )
}

/** Compact strip for Staff and Manager: the same clock, always labelled Replay. */
export function ReplayStrip({ className }: { className?: string }) {
  const { clock, run } = useSession()
  const milestones = useMemo(() => (run ? tableMilestones(run.timeline, run.focusTableId) : []), [run])
  return (
    <section
      aria-label="Replay controls"
      className={cn('flex flex-wrap items-center gap-x-4 gap-y-1 rounded-xl border bg-card px-3 py-1.5 sm:flex-nowrap', className)}
    >
      <Badge variant="replay">Replay</Badge>
      <Button variant="ghost" size="icon-lg" onClick={clock.toggle} disabled={!run} aria-label={clock.playing ? 'Pause' : 'Play'}>
        {clock.playing ? <Pause /> : <Play />}
      </Button>
      <p className="tnum shrink-0 text-[15px] font-semibold">
        {clockLabel(clock.atMs)} <span className="font-normal text-muted-foreground">/ {clockLabel(clock.durationMs)}</span>
      </p>
      <div className="order-last w-full sm:order-none sm:flex-1">
        <Scrubber milestones={milestones} showLabels={false} />
      </div>
      <div className="hidden sm:block">
        <SpeedControl compact />
      </div>
    </section>
  )
}
