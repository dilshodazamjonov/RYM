import { CheckCircle2, Info } from 'lucide-react'
import { Skeleton } from '@/components/ui/skeleton'
import type { Heatmap } from '@/data/api/analytics'
import type { HeatmapState } from '@/data/api/useHeatmap'
import { clockLabel } from '@/domain/format'

const LOW = [241, 245, 242]
const HIGH = [11, 96, 78]

function cellColor(v: number, max: number): string {
  if (v <= 0 || max <= 0) return 'rgb(246,247,244)'
  const t = Math.sqrt(v / max) // perceptual spread for long-tailed dwell
  const c = LOW.map((lo, i) => Math.round(lo + (HIGH[i]! - lo) * t))
  return `rgb(${c[0]},${c[1]},${c[2]})`
}

function fmt(n: number): string {
  return n.toLocaleString('en-US', { maximumFractionDigits: 1, minimumFractionDigits: 1 })
}

function Grid({ heatmap }: { heatmap: Heatmap }) {
  const { width, height } = heatmap.grid
  const max = heatmap.max_cell_person_seconds
  return (
    <div
      role="img"
      aria-label={`Movement heatmap, ${width} by ${height} cells of the camera image, ${fmt(heatmap.total_person_seconds)} person-seconds in total, busiest cell ${fmt(max)} person-seconds.`}
      className="grid aspect-[16/9] w-full overflow-hidden rounded-lg border"
      style={{ gridTemplateColumns: `repeat(${width}, 1fr)`, gridTemplateRows: `repeat(${height}, 1fr)` }}
      data-testid="heatmap-grid"
    >
      {heatmap.cells.flatMap((row, r) => row.map((v, c) => <span key={`${r}-${c}`} style={{ background: cellColor(v, max) }} title={`${fmt(v)} person-s`} />))}
    </div>
  )
}

export function HeatmapPanel({ state, cameraId }: { state: HeatmapState; cameraId: string }) {
  const h = state.heatmap
  return (
    <section aria-labelledby="heatmap-title" className="flex min-h-0 flex-col gap-3 rounded-2xl border bg-card p-5" data-testid="heatmap">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 id="heatmap-title" className="text-[21px] font-bold tracking-[-0.02em]">
          Where people spent time
        </h2>
        <p className="text-sm text-muted-foreground">Camera {cameraId} · time-weighted floor positions</p>
      </div>
      {state.status === 'error' ? (
        <p role="alert" className="flex items-start gap-1.5 text-sm font-semibold text-destructive">
          <Info aria-hidden="true" className="mt-0.5 size-4 shrink-0" /> Heatmap unavailable: {state.error}
        </p>
      ) : !h ? (
        <Skeleton className="aspect-[16/9] w-full rounded-lg" />
      ) : h.total_person_seconds === 0 ? (
        <p className="rounded-lg bg-muted p-6 text-sm text-muted-foreground">No movement recorded yet in 0:00–{clockLabel(h.included_until_ms)}.</p>
      ) : (
        <>
          <Grid heatmap={h} />
          <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2 text-[13px] text-muted-foreground">
            <div className="flex items-center gap-2" aria-hidden="true">
              <span>0</span>
              <span className="h-2.5 w-36 rounded-full" style={{ background: `linear-gradient(90deg, ${cellColor(0.0001, 1)}, ${cellColor(0.25, 1)}, ${cellColor(1, 1)})` }} />
              <span className="tnum">{fmt(h.max_cell_person_seconds)} person-s per cell</span>
            </div>
            <span className="tnum" data-testid="heatmap-total">
              {fmt(h.total_person_seconds)} person-seconds · 0:00–{clockLabel(h.included_until_ms)}
            </span>
          </div>
          <p className="flex items-start gap-1.5 text-xs text-muted-foreground">
            {h.mass_check.equal && <CheckCircle2 aria-hidden="true" className="mt-0.5 size-3.5 shrink-0 text-good" />}
            {h.grid.width}×{h.grid.height} grid over the camera image, top-left origin. Tracker identities, not unique people; reliable
            floor points only; 1-second bins that ended by the playhead.{h.mass_check.equal ? ' Grid total equals the API’s independent sum.' : ''}
          </p>
        </>
      )}
    </section>
  )
}
