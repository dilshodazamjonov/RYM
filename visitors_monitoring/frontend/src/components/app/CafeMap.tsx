import { useEffect, useRef } from 'react'
import { Film, Info } from 'lucide-react'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group'
import type { MediaEntry } from '@/data/api/catalog'
import type { HeatmapState } from '@/data/api/useHeatmap'
import { counterMaskSummary, maskedByCounter, type CafeLayout, type Pt, type Rect } from '@/data/layouts/g421'
import { heatOpacity } from '@/data/layouts/heatScale'
import { clockLabel } from '@/domain/format'

export type MapLayer = 'heatmap' | 'layout' | 'camera'
export type Focus = 'entries' | 'counter' | null

const W = 1920
const H = 1072
const HEAT = [11, 96, 78] as const
const ACCENT = '#cb5510'
const COUNTER = '#24473f'
const OUTLINE = '#aebbb5'

const px = (r: Rect) => ({ x: r.x0 * W, y: r.y0 * H, width: (r.x1 - r.x0) * W, height: (r.y1 - r.y0) * H })
const mid = ([a, b]: readonly [Pt, Pt]): Pt => [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2]

/** Minimal layout: outlined areas, the entrance line and leader lines (drawn above the heat). */
function Areas({ layout, focus, onCamera }: { layout: CafeLayout; focus: Focus; onCamera: boolean }) {
  const stroke = onCamera ? 'rgba(255,255,255,0.9)' : OUTLINE
  const t = layout.entrance.threshold
  const gate = mid(t)
  return (
    <g data-testid="cafe-layout">
      {layout.areas.map((a) => (
        <g key={a.id}>
          <rect {...px(a.rect)} fill="none" stroke={stroke} strokeWidth={3} data-area={a.id} />
          {/* Leader lines go with their labels, which phones hide. */}
          <line className="max-sm:hidden" x1={a.callout[0] * W} y1={a.callout[1] * H + 22} x2={a.callout[0] * W} y2={a.rect.y0 * H} stroke={stroke} strokeWidth={2} />
        </g>
      ))}
      <line x1={layout.entranceCallout[0] * W} y1={layout.entranceCallout[1] * H + 22} x2={gate[0] * W} y2={gate[1] * H} stroke={stroke} strokeWidth={2} />
      <line
        x1={t[0][0] * W}
        y1={t[0][1] * H}
        x2={t[1][0] * W}
        y2={t[1][1] * H}
        stroke={focus === 'entries' ? ACCENT : onCamera ? '#ffffff' : '#2f5f52'}
        strokeWidth={focus === 'entries' ? 18 : 12}
        strokeLinecap="round"
        data-testid="map-entrance"
        data-focus={focus === 'entries'}
      />
    </g>
  )
}

/** Solid service counter; its right edge (the customer side) is marked, and highlighted on focus. */
function Counter({ layout, focus }: { layout: CafeLayout; focus: Focus }) {
  const r = px(layout.counter)
  const edge = focus === 'counter' ? 22 : 12
  return (
    <g data-testid="map-counter" data-focus={focus === 'counter'}>
      <rect {...r} fill={COUNTER} />
      <rect x={r.x + r.width - edge} y={r.y} width={edge} height={r.height} fill={focus === 'counter' ? ACCENT : '#7f9a90'} />
    </g>
  )
}

function HeatCells({ heat, layout }: { heat: NonNullable<HeatmapState['heatmap']>; layout: CafeLayout | null }) {
  const { width, height } = heat.grid
  const cw = W / width
  const ch = H / height
  const max = heat.max_cell_person_seconds
  const masked = layout ? counterMaskSummary(layout, heat.cells).cells : 0
  const rects = heat.cells.flatMap((row, r) =>
    row.map((v, c) => {
      const o = heatOpacity(v, max)
      if (o === 0) return null
      // Visualisation mask only: no heat is drawn inside or behind the service counter.
      if (layout && maskedByCounter(layout, c, r, width, height)) return null
      return <rect key={`${r}-${c}`} x={c * cw} y={r * ch} width={cw} height={ch} fill={`rgb(${HEAT.join(',')})`} fillOpacity={o} />
    }),
  )
  return (
    <g data-testid="heat-cells" data-grid={`${width}x${height}`} data-total={heat.total_person_seconds} data-masked={masked}>
      {rects}
    </g>
  )
}

/** Paused frame of the verified recording at the playhead (the video never drives the clock here). */
function CameraFrame({ media, atMs }: { media: MediaEntry; atMs: number }) {
  const ref = useRef<HTMLVideoElement>(null)
  const t = (atMs - media.offsetMs) / 1000
  useEffect(() => {
    const v = ref.current
    if (!v) return
    const seek = () => {
      if (Math.abs(v.currentTime - t) > 0.02) v.currentTime = Math.max(0, Math.min(t, v.duration - 0.02 || t))
    }
    if (v.readyState >= 1) seek()
    v.addEventListener('loadedmetadata', seek)
    return () => v.removeEventListener('loadedmetadata', seek)
  }, [t])
  return (
    <video
      ref={ref}
      src={`/local-media/${media.file}`}
      muted
      playsInline
      preload="auto"
      className="absolute inset-0 size-full object-fill"
      aria-label={`Café camera at ${clockLabel(atMs)}`}
      data-testid="map-camera"
      data-offset={media.offsetMs}
    />
  )
}

export interface CafeMapProps {
  layout: CafeLayout | null
  heat: HeatmapState
  /** Why the heat layer cannot be shown at all (e.g. the API lacks the 5B.2 routes). */
  heatUnavailable: string | null
  layer: MapLayer
  onLayer: (l: MapLayer) => void
  focus: Focus
  onFocus: (f: Focus) => void
  /** Verified box-only recording available on this machine, if any. */
  camera: MediaEntry | null
  /** Recordings exist for this run but not on this machine. */
  cameraMissing: boolean
  atMs: number
  onWatch?: (atMs: number) => void
  compact?: boolean
}

/**
 * "Where people spent time": the API heat cells over a minimal café layout, both in the camera's
 * own perspective (normalised, top-left origin, 1920×1072, fitted), or the layout alone, or the
 * camera frame. The counter hides heat behind it in the drawing only.
 */
export function CafeMap(props: CafeMapProps) {
  const { layout, heat, heatUnavailable, layer: wanted, onLayer, focus, onFocus, camera, cameraMissing, atMs, onWatch, compact } = props
  const h = heat.heatmap
  // Without a matching layout there is nothing to show on its own; without footage, no camera.
  const layer: MapLayer = (wanted === 'layout' && !layout) || (wanted === 'camera' && !camera && !cameraMissing) ? 'heatmap' : wanted
  const inClip = camera ? atMs >= camera.coverage[0] && atMs < camera.coverage[1] : false
  const onCamera = layer === 'camera' && inClip
  const showHeat = layer === 'heatmap' && h !== null
  const options: [MapLayer, string][] = [
    ['heatmap', 'Heatmap'],
    ...(layout ? ([['layout', 'Layout']] as [MapLayer, string][]) : []),
    ...(camera || cameraMissing ? ([['camera', 'Camera']] as [MapLayer, string][]) : []),
  ]
  return (
    <section
      aria-labelledby="map-title"
      className={cn('flex min-h-0 flex-col gap-3 rounded-2xl border bg-card p-4 sm:p-5', compact && 'lg:h-full')}
      data-testid="cafe-map"
      data-layer={layer}
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 id="map-title" className="text-[21px] font-bold tracking-[-0.02em]">
          Where people spent time
        </h2>
        {options.length > 1 && (
          <ToggleGroup
            type="single"
            variant="segment"
            size="segment"
            spacing={1}
            value={layer}
            onValueChange={(v) => v && onLayer(v as MapLayer)}
            aria-label="Map view"
            className={options.length === 3 ? 'w-[300px] max-w-full' : 'w-[220px]'}
          >
            {options.map(([value, label]) => (
              <ToggleGroupItem key={value} value={value}>
                {label}
              </ToggleGroupItem>
            ))}
          </ToggleGroup>
        )}
      </div>

      {/* In the fixed-height Replay layout the frame fits the space left (by height or width), keeping the 1920×1072 aspect. */}
      <div className={cn('w-full', compact && 'lg:grid lg:min-h-0 lg:flex-1 lg:place-items-center lg:[container-type:size]')}>
        <div
          className={cn('relative w-full overflow-hidden rounded-xl border bg-[#fafbf9]', compact && 'lg:w-[min(100cqw,calc(100cqh*1920/1072))]')}
          style={{ aspectRatio: `${W} / ${H}` }}
          data-testid="map-frame"
        >
          {onCamera && camera && <CameraFrame media={camera} atMs={atMs} />}
          <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="xMidYMid meet" className="absolute inset-0 size-full" role="img" aria-label={mapLabel(props, layer)}>
            {layout && layer === 'layout' && layout.areas.map((a) => <rect key={a.id} {...px(a.rect)} fill="#eef2ef" />)}
            {showHeat && <HeatCells heat={h} layout={layout} />}
            {layout && <Areas layout={layout} focus={focus} onCamera={onCamera} />}
            {layout && !onCamera && <Counter layout={layout} focus={focus} />}
          </svg>

          {layout && (
            <>
              {layout.areas.map((a) => (
                <span
                  key={a.id}
                  style={{ left: `${a.callout[0] * 100}%`, top: `${a.callout[1] * 100}%` }}
                  className="absolute hidden -translate-x-1/2 -translate-y-1/2 rounded-md border bg-card px-2 py-0.5 text-xs font-semibold whitespace-nowrap text-foreground shadow-sm sm:inline"
                >
                  {a.label}
                </span>
              ))}
              <button
                type="button"
                style={{ left: `${layout.entranceCallout[0] * 100}%`, top: `${layout.entranceCallout[1] * 100}%` }}
                aria-pressed={focus === 'entries'}
                onClick={() => onFocus(focus === 'entries' ? null : 'entries')}
                className={cn(
                  'absolute min-h-6 -translate-x-1/2 -translate-y-1/2 rounded-md border px-2 py-0.5 text-[11px] font-semibold whitespace-nowrap shadow-sm outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50 sm:text-xs',
                  focus === 'entries' ? 'border-[#cb5510] bg-[#cb5510] text-white' : 'bg-card text-foreground hover:bg-muted',
                )}
                data-testid="map-label-entrance"
              >
                Right entrance
              </button>
              {!onCamera && (
                <button
                  type="button"
                  style={{
                    left: `${((layout.counter.x0 + layout.counter.x1) / 2) * 100}%`,
                    top: `${((layout.counter.y0 + layout.counter.y1) / 2) * 100}%`,
                  }}
                  aria-pressed={focus === 'counter'}
                  onClick={() => onFocus(focus === 'counter' ? null : 'counter')}
                  className={cn(
                    'absolute -translate-x-1/2 -translate-y-1/2 rounded-md px-1.5 py-0.5 text-center text-[11px] leading-tight font-semibold text-white outline-none focus-visible:ring-[3px] focus-visible:ring-white/70 sm:text-sm',
                    focus === 'counter' && 'underline decoration-2 underline-offset-4',
                  )}
                  data-testid="map-label-counter"
                >
                  Service
                  <br />
                  counter
                </button>
              )}
            </>
          )}

          {/* States: loading, unavailable, empty, camera outside the clip. */}
          {layer === 'heatmap' && !h && (
            <Overlay>
              {heatUnavailable ? (
                <p className="flex items-start gap-1.5 text-sm" data-testid="heat-unavailable">
                  <Info aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
                  Time spent is not available here: {heatUnavailable}
                </p>
              ) : heat.status === 'error' ? (
                <p role="alert" className="text-sm font-semibold text-destructive" data-testid="heat-unavailable">
                  Time spent could not be loaded: {heat.error}
                </p>
              ) : (
                <Skeleton className="h-4 w-40" />
              )}
            </Overlay>
          )}
          {layer === 'heatmap' && h && h.total_person_seconds === 0 && (
            <Overlay>
              <p className="text-sm" data-testid="heat-empty">
                No time recorded yet by {clockLabel(h.included_until_ms)}.
              </p>
            </Overlay>
          )}
          {layer === 'camera' && !onCamera && (
            <Overlay>
              <div className="flex flex-col items-center gap-2 text-center text-sm" data-testid="camera-unavailable">
                {camera ? (
                  <>
                    <p>
                      Camera footage covers {clockLabel(camera.coverage[0])}–{clockLabel(camera.coverage[1])} only; this view is at {clockLabel(atMs)}.
                    </p>
                    {onWatch && (
                      <Button size="sm" onClick={() => onWatch(camera.coverage[0])}>
                        <Film data-icon="inline-start" />
                        Go to {clockLabel(camera.coverage[0])}
                      </Button>
                    )}
                  </>
                ) : (
                  <p>The café recording is not on this machine.</p>
                )}
              </div>
            </Overlay>
          )}
        </div>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-1 text-[13px] text-muted-foreground">
        {showHeat && h.total_person_seconds > 0 ? (
          <div className="flex items-center gap-2" aria-hidden="true">
            <span>Less time</span>
            <span
              className="h-2.5 w-32 rounded-full"
              style={{ background: `linear-gradient(90deg, rgba(${HEAT.join(',')},${heatOpacity(0.001, 1)}), rgba(${HEAT.join(',')},${heatOpacity(1, 1)}))` }}
            />
            <span>More time</span>
          </div>
        ) : (
          <span />
        )}
        <span className="tnum">
          {layout ? 'Approximate café layout' : 'Camera grid, no layout for this camera'}
          {showHeat && (
            <span data-testid="heatmap-scope">
              {' '}
              · {clockLabel(0)}–{clockLabel(h.included_until_ms)}
            </span>
          )}
        </span>
      </div>
      {!compact && layer !== 'camera' && (
        <p className="flex items-start gap-2 rounded-xl bg-muted/60 px-3 py-2.5 text-sm text-muted-foreground" data-testid="map-note">
          <Info aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
          <span>
            {layer === 'layout'
              ? 'Rectangles mark approximate locations, as seen from the café camera. Customers reach the counter from the right.'
              : `Darker areas show more time spent there.${layout ? ' The staff side of the counter is hidden.' : ''} Not unique visitors, queues or free tables.`}
          </span>
        </p>
      )}
    </section>
  )
}

function Overlay({ children }: { children: React.ReactNode }) {
  return (
    <div className="pointer-events-none absolute inset-0 grid place-items-center bg-card/60 p-4">
      <div className="pointer-events-auto max-w-md rounded-lg bg-card/95 px-4 py-3 shadow-sm">{children}</div>
    </div>
  )
}

function mapLabel({ heat, layout, atMs }: CafeMapProps, layer: MapLayer): string {
  if (layer === 'camera') return `Café camera view at ${clockLabel(atMs)}`
  if (layer === 'layout') return 'Approximate café layout: service counter at the lower left, lounge and seating at the back, right entrance, coffee station at the lower right.'
  const h = heat.heatmap
  if (!h) return 'Where people spent time: not available'
  return `Where people spent time, 0:00 to ${clockLabel(h.included_until_ms)}${layout ? ', over an approximate café layout; the staff side of the counter is hidden' : ''}. Darker areas mean more time.`
}
