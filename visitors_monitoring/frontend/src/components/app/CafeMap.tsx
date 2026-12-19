import { useEffect, useMemo, useRef, useState } from 'react'
import { Film, Info } from 'lucide-react'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group'
import type { MediaEntry } from '@/data/api/catalog'
import type { HeatmapState } from '@/data/api/useHeatmap'
import { counterMaskSummary, maskedByCounter, trafficAreas, type CafeLayout, type Pt, type Rect, type TrafficArea } from '@/data/layouts/g421'
import { fieldPixels, heatCss, heatGradientCss, heatLevel, smoothField } from '@/data/layouts/heatScale'
import { clockLabel, durationLabel } from '@/domain/format'
import { trafficHeadline, zoneRows, type ZoneRow } from '@/domain/zoneTraffic'
import type { Focus, MapLayer } from './mapLayer'

export type { Focus, MapLayer } from './mapLayer'

const W = 1920
const H = 1072
const ACCENT = '#cb5510'
const COUNTER = '#24473f'
const OUTLINE = '#b7c3be'
/** Display smoothing: 6 output pixels per API cell, blur sigma of half a cell. */
const FIELD_SCALE = 6
const FIELD_SIGMA = 3

const px = (r: Rect) => ({ x: r.x0 * W, y: r.y0 * H, width: (r.x1 - r.x0) * W, height: (r.y1 - r.y0) * H })
const mid = ([a, b]: readonly [Pt, Pt]): Pt => [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2]
const pct = (v: number) => `${Math.round(v * 100)}%`

/** Plain outlined areas, the entrance line and leader lines (drawn above the heat). */
function Areas({ layout, focus, onCamera }: { layout: CafeLayout; focus: Focus; onCamera: boolean }) {
  const stroke = onCamera ? 'rgba(255,255,255,0.9)' : OUTLINE
  const t = layout.entrance.threshold
  const gate = mid(t)
  return (
    <g data-testid="cafe-layout">
      {layout.areas.map((a) => (
        <g key={a.id}>
          <rect {...px(a.rect)} fill="none" stroke={stroke} strokeWidth={3} rx={10} data-area={a.id} />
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

/** Solid service counter (staff side); its right edge (the customer side) is marked. */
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

/** Traffic: each area glows with its share of the busiest area's visits (zone-level, no invented positions). */
function TrafficGlow({ areas, rows, selected }: { areas: TrafficArea[]; rows: ZoneRow[]; selected: string | null }) {
  const max = Math.max(0, ...rows.map((r) => r.visits))
  return (
    <g data-testid="traffic-areas">
      <defs>
        <filter id="rym-glow" x="-30%" y="-30%" width="160%" height="160%">
          <feGaussianBlur stdDeviation="26" />
        </filter>
      </defs>
      {areas.map((a) => {
        const row = rows.find((r) => r.zoneId === a.zoneId)
        const visits = row?.visits ?? 0
        const level = visits > 0 ? 0.18 + 0.82 * heatLevel(visits, max) : 0
        const r = px(a.rect)
        return (
          <g key={a.zoneId} data-zone={a.zoneId} data-visits={visits} data-level={level.toFixed(3)}>
            {visits > 0 && <rect {...r} rx={18} fill={heatCss(level)} opacity={0.95} filter="url(#rym-glow)" />}
            <rect {...r} rx={12} fill={visits > 0 ? heatCss(level, 0.7) : '#eef1ef'} />
            <rect {...r} rx={12} fill="none" stroke={selected === a.zoneId ? ACCENT : 'rgba(36,71,63,0.35)'} strokeWidth={selected === a.zoneId ? 10 : 3} />
          </g>
        )
      })}
    </g>
  )
}

/** Time spent: the API grid as a smooth field (display only); the counter mask is applied before smoothing. */
function TimeField({ heat, layout }: { heat: NonNullable<HeatmapState['heatmap']>; layout: CafeLayout | null }) {
  const ref = useRef<HTMLCanvasElement>(null)
  const { width, height } = heat.grid
  const field = useMemo(
    () => smoothField(heat.cells, FIELD_SCALE, FIELD_SIGMA, layout ? (c, r) => maskedByCounter(layout, c, r, width, height) : undefined),
    [heat.cells, layout, width, height],
  )
  useEffect(() => {
    const canvas = ref.current
    const ctx = canvas?.getContext('2d')
    if (!canvas || !ctx) return // e.g. a test DOM without canvas
    canvas.width = field.width
    canvas.height = field.height
    ctx.putImageData(new ImageData(fieldPixels(field), field.width, field.height), 0, 0)
  }, [field])
  const masked = layout ? counterMaskSummary(layout, heat.cells).cells : 0
  return (
    <canvas
      ref={ref}
      className="absolute inset-0 size-full"
      aria-hidden="true"
      data-testid="heat-field"
      data-grid={`${width}x${height}`}
      data-total={heat.total_person_seconds}
      data-masked={masked}
    />
  )
}

/** Hatched overlay where the camera only partly sees an area (heat under-shows it). */
function PartialCoverage({ rect }: { rect: Rect }) {
  return (
    <g data-testid="partial-coverage">
      <defs>
        <pattern id="rym-hatch" width="22" height="22" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
          <line x1="0" y1="0" x2="0" y2="22" stroke="#24473f" strokeWidth="5" strokeOpacity="0.38" />
        </pattern>
      </defs>
      <rect {...px(rect)} fill="url(#rym-hatch)" stroke="#24473f" strokeOpacity={0.5} strokeWidth={3} strokeDasharray="14 10" />
    </g>
  )
}

export interface CafeMapProps {
  layout: CafeLayout | null
  heat: HeatmapState
  /** Why the API layers cannot be shown at all (e.g. the API lacks the 5B.2 routes). */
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
  /** Counter visit events at the map's instant (same figure as the "Counter visits" card). */
  counterVisits?: number | null
}

/**
 * Café map in the camera's own perspective (normalised, 1920×1072). Traffic (default): recorded
 * visits per area from the API's qualified zone stays. Time spent: the API's person-seconds grid,
 * drawn smoothly. Camera: the verified recording. The solid counter hides the staff side.
 */
export function CafeMap(props: CafeMapProps) {
  const { layout, heat, heatUnavailable, layer: wanted, onLayer, focus, onFocus, camera, cameraMissing, atMs, onWatch, compact } = props
  const h = heat.heatmap
  const j = heat.journeys
  const [picked, setPicked] = useState<string | null>(null)
  const selected = focus === 'counter' ? 'counter' : picked
  const select = (zone: string | null) => {
    const next = zone === selected ? null : zone
    setPicked(next === 'counter' ? null : next)
    onFocus(next === 'counter' ? 'counter' : focus === 'counter' ? null : focus)
  }
  const layer: MapLayer = wanted === 'camera' && !camera && !cameraMissing ? 'traffic' : wanted
  const inClip = camera ? atMs >= camera.coverage[0] && atMs < camera.coverage[1] : false
  const onCamera = layer === 'camera' && inClip
  const counterVisits = props.counterVisits ?? null
  const rows = useMemo(() => (j ? zoneRows(j, h, layout !== null, counterVisits) : []), [j, h, layout, counterVisits])
  const areas = layout ? trafficAreas(layout) : []
  const counterRow = rows.find((r) => r.zoneId === 'counter')
  const counterArea = areas.find((a) => a.zoneId === 'counter')
  const showTraffic = layer === 'traffic' && j !== null
  const showTime = layer === 'time' && h !== null
  const partialCounter = showTime && counterArea !== undefined && counterRow?.coverage === 'partial'
  const options: [MapLayer, string][] = [
    ['traffic', 'Traffic'],
    ['time', 'Time spent'],
    ...(camera || cameraMissing ? ([['camera', 'Camera']] as [MapLayer, string][]) : []),
  ]
  const labelFor = (row: ZoneRow) => (layer === 'time' ? durationLabel(row.dwellMs) : `${row.visits}`)

  return (
    <section
      aria-labelledby="map-title"
      className={cn('flex min-h-0 flex-col gap-3 rounded-2xl border bg-card p-4 sm:p-5', compact && 'lg:h-full')}
      data-testid="cafe-map"
      data-layer={layer}
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0">
          <h2 id="map-title" className="text-[21px] font-bold tracking-[-0.02em]">
            {layer === 'time' ? 'Where people spent time' : layer === 'camera' ? 'Café camera' : 'Where people went'}
          </h2>
          {!compact && showTraffic && (
            <p className="text-sm text-muted-foreground" data-testid="traffic-headline">
              {trafficHeadline(rows)}
            </p>
          )}
        </div>
        <ToggleGroup
          type="single"
          variant="segment"
          size="segment"
          spacing={1}
          value={layer}
          onValueChange={(v) => v && onLayer(v as MapLayer)}
          aria-label="Map view"
          className={options.length === 3 ? 'w-[330px] max-w-full' : 'w-[240px] max-w-full'}
        >
          {options.map(([value, label]) => (
            <ToggleGroupItem key={value} value={value} data-testid={`layer-${value}`}>
              {label}
            </ToggleGroupItem>
          ))}
        </ToggleGroup>
      </div>

      <div className={cn('w-full', compact && 'lg:grid lg:min-h-0 lg:flex-1 lg:place-items-center lg:[container-type:size]')}>
        <div
          className={cn('relative w-full overflow-hidden rounded-xl border bg-[#f7f8f6]', compact && 'lg:w-[min(100cqw,calc(100cqh*1920/1072))]')}
          style={{ aspectRatio: `${W} / ${H}` }}
          data-testid="map-frame"
        >
          {onCamera && camera && <CameraFrame media={camera} atMs={atMs} />}
          {!onCamera && layout && (
            <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="xMidYMid meet" className="absolute inset-0 size-full" aria-hidden="true">
              {layout.areas.map((a) => (
                <rect key={a.id} {...px(a.rect)} rx={10} fill="#eceff0" />
              ))}
            </svg>
          )}
          {showTime && <TimeField heat={h} layout={layout} />}
          <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="xMidYMid meet" className="absolute inset-0 size-full" role="img" aria-label={mapLabel(props, layer, rows)}>
            {showTraffic && layout && <TrafficGlow areas={areas} rows={rows} selected={selected} />}
            {partialCounter && counterArea && <PartialCoverage rect={counterArea.rect} />}
            {layout && <Areas layout={layout} focus={focus} onCamera={onCamera} />}
            {layout && !onCamera && <Counter layout={layout} focus={focus} />}
          </svg>

          {layout && !onCamera && (
            <>
              {layout.areas.map((a) => {
                const zoneId = a.id === 'seating' ? 'tables' : a.id
                const row = rows.find((r) => r.zoneId === zoneId)
                const figure = (showTraffic || showTime) && row ? labelFor(row) : null
                return (
                  <button
                    key={a.id}
                    type="button"
                    style={{ left: `${a.callout[0] * 100}%`, top: `${a.callout[1] * 100}%` }}
                    aria-pressed={selected === zoneId}
                    aria-label={figure ? `${a.label}: ${layer === 'time' ? figure : `${figure} visits`}` : a.label}
                    onClick={() => select(zoneId)}
                    className={cn(
                      'absolute flex min-h-6 -translate-x-1/2 -translate-y-1/2 items-baseline gap-1.5 rounded-md border px-2 py-0.5 text-[11px] font-semibold whitespace-nowrap shadow-sm outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50 sm:text-xs',
                      selected === zoneId ? 'border-[#cb5510] bg-[#cb5510] text-white' : 'bg-card text-foreground hover:bg-muted',
                    )}
                    data-testid={`map-label-${zoneId}`}
                  >
                    <span className={cn(figure && 'max-sm:hidden')}>{a.label}</span>
                    {figure && <span className="tnum font-bold">{figure}</span>}
                  </button>
                )
              })}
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
              <button
                type="button"
                style={{
                  left: `${((layout.counter.x0 + layout.counter.x1) / 2) * 100}%`,
                  top: `${((layout.counter.y0 + layout.counter.y1) / 2) * 100}%`,
                }}
                aria-pressed={focus === 'counter'}
                aria-label={counterRow ? `Service counter: ${counterRow.visits} recorded visits` : 'Service counter'}
                onClick={() => select('counter')}
                className={cn(
                  'absolute flex -translate-x-1/2 -translate-y-1/2 flex-col items-center rounded-md px-1.5 py-0.5 text-center leading-tight text-white outline-none focus-visible:ring-[3px] focus-visible:ring-white/70',
                  focus === 'counter' && 'ring-2 ring-[#cb5510]',
                )}
                data-testid="map-label-counter"
                data-visits={counterRow?.visits}
              >
                <span className="text-[9px] font-semibold tracking-wide uppercase opacity-85 sm:text-xs">Counter</span>
                {counterRow && (
                  <>
                    <span className="tnum text-[20px] leading-none font-bold sm:text-[34px]" data-testid="map-counter-visits">
                      {counterRow.visits}
                    </span>
                    <span className="text-[9px] font-semibold sm:text-xs">visits</span>
                  </>
                )}
              </button>
              {partialCounter && counterArea && (
                <span
                  style={{ left: `${((counterArea.rect.x0 + counterArea.rect.x1) / 2) * 100}%`, top: `${(counterArea.rect.y0 + 0.06) * 100}%` }}
                  className="pointer-events-none absolute hidden -translate-x-1/2 rounded bg-card/95 px-1.5 py-0.5 text-[11px] font-semibold whitespace-nowrap text-foreground shadow-sm sm:inline"
                  data-testid="partial-coverage-label"
                >
                  Partly out of view
                </span>
              )}
            </>
          )}

          {/* States: loading, unavailable, empty, camera outside the clip. */}
          {layer === 'traffic' && !j && (
            <Overlay>
              <StateText unavailable={heatUnavailable} error={heat.journeysError ?? (heat.status === 'error' ? heat.error : null)} what="Visits by area" />
            </Overlay>
          )}
          {layer === 'time' && !h && (
            <Overlay>
              <StateText unavailable={heatUnavailable} error={heat.error} what="Time spent" />
            </Overlay>
          )}
          {layer === 'time' && h && h.total_person_seconds === 0 && (
            <Overlay>
              <p className="text-sm" data-testid="heat-empty">
                No time recorded yet by {clockLabel(h.included_until_ms)}.
              </p>
            </Overlay>
          )}
          {layer === 'traffic' && j && rows.every((r) => r.visits === 0) && (
            <Overlay>
              <p className="text-sm" data-testid="traffic-empty">
                No area visits recorded yet by {clockLabel(j.timeline.as_of_ms)}.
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
        {showTraffic || (showTime && h.total_person_seconds > 0) ? (
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
            <div className="flex items-center gap-2" aria-hidden="true" data-testid="heat-legend">
              <span>{layer === 'traffic' ? 'Fewer visits' : 'Less time'}</span>
              <span className="h-2.5 w-28 rounded-full border border-black/5 sm:w-32" style={{ background: heatGradientCss() }} />
              <span>{layer === 'traffic' ? 'More visits' : 'More time'}</span>
            </div>
            {partialCounter && (
              <span className="flex items-center gap-1.5">
                <span
                  aria-hidden="true"
                  className="inline-block size-3 rounded-[3px] border border-[#24473f]/50 bg-[repeating-linear-gradient(45deg,rgba(36,71,63,0.45)_0_2px,transparent_2px_5px)]"
                />
                Partial camera view
              </span>
            )}
          </div>
        ) : (
          <span />
        )}
        <span className="tnum">
          {layout ? 'Approximate café layout' : 'Camera grid, no layout for this camera'}
          {showTraffic && <span data-testid="heatmap-scope"> · {clockLabel(0)}–{clockLabel(j.timeline.as_of_ms)}</span>}
          {showTime && <span data-testid="heatmap-scope"> · {clockLabel(0)}–{clockLabel(h.included_until_ms)}</span>}
        </span>
      </div>

      {!compact && (showTraffic || showTime) && rows.length > 0 && <ZoneSummary rows={rows} layer={layer} selected={selected} onSelect={select} />}
      {!compact && layer !== 'camera' && (
        <p className="flex items-start gap-2 rounded-xl bg-muted/60 px-3 py-2.5 text-sm text-muted-foreground" data-testid="map-note">
          <Info aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
          <span>
            {layer === 'traffic'
              ? 'Measured: recorded visits to each area (a stay of at least 3 s at the counter, 2 s elsewhere). Includes repeat visits; not unique customers, purchases or queues.'
              : `Measured: time observed in each area. The heat shows only time with a reliable floor position, smoothed for reading.${
                  partialCounter ? ' Hatched: partly out of the camera’s view, so the heat there under-shows activity.' : ''
                }${layout ? ' The staff side of the counter is hidden.' : ''}`}
          </span>
        </p>
      )}
    </section>
  )
}

function StateText({ unavailable, error, what }: { unavailable: string | null; error: string | null; what: string }) {
  if (unavailable) {
    return (
      <p className="flex items-start gap-1.5 text-sm" data-testid="heat-unavailable">
        <Info aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
        {what} {what === 'Time spent' ? 'is' : 'are'} not available here: {unavailable}
      </p>
    )
  }
  if (error) {
    return (
      <p role="alert" className="text-sm font-semibold text-destructive" data-testid="heat-unavailable">
        {what} could not be loaded: {error}
      </p>
    )
  }
  return <Skeleton className="h-4 w-40" />
}

/** Ranked, labelled bars: the readable version of the map (and its table view). */
function ZoneSummary({ rows, layer, selected, onSelect }: { rows: ZoneRow[]; layer: MapLayer; selected: string | null; onSelect: (z: string) => void }) {
  const time = layer === 'time'
  const value = (r: ZoneRow) => (time ? r.dwellMs : r.visits)
  const sorted = [...rows].sort((a, b) => value(b) - value(a) || a.label.localeCompare(b.label))
  const max = Math.max(0, ...rows.map(value))
  const totalMs = rows.reduce((a, r) => a + r.dwellMs, 0)
  return (
    <div className="flex flex-col gap-1" data-testid="zone-summary" data-layer={layer}>
      <h3 className="text-sm font-semibold text-muted-foreground">{time ? 'Observed time by area' : 'Recorded visits by area'}</h3>
      <ul className="flex flex-col gap-0.5">
        {sorted.map((r) => {
          const v = value(r)
          const level = v > 0 ? 0.18 + 0.82 * heatLevel(v, max) : 0
          return (
            <li key={r.zoneId}>
              <button
                type="button"
                onClick={() => onSelect(r.zoneId)}
                aria-pressed={selected === r.zoneId}
                className={cn(
                  'grid w-full grid-cols-[minmax(104px,9rem)_1fr_auto] items-center gap-3 rounded-lg px-2 py-1.5 text-left text-sm transition-colors hover:bg-muted/60',
                  selected === r.zoneId && 'bg-muted',
                )}
                data-testid={`zone-row-${r.zoneId}`}
                data-visits={r.visits}
                data-dwell-ms={r.dwellMs}
                data-located-ms={r.locatedMs ?? ''}
                data-coverage={r.coverage}
              >
                <span className={cn('truncate font-semibold', r.zoneId === 'counter' && 'text-brand')}>{r.label}</span>
                <span className="h-3 overflow-hidden rounded-full bg-muted" aria-hidden="true">
                  <span className="block h-full rounded-full" style={{ width: `${max > 0 ? (v / max) * 100 : 0}%`, background: heatCss(level) }} />
                </span>
                <span className="tnum text-right font-semibold whitespace-nowrap">
                  {time ? durationLabel(r.dwellMs) : `${r.visits} · ${pct(r.share)}`}
                  {time && r.coverage === 'partial' && <span className="ml-1.5 text-xs font-normal text-muted-foreground">partly seen</span>}
                </span>
              </button>
              {selected === r.zoneId && (
                <p className="px-2 pb-1.5 text-[13px] text-muted-foreground" data-testid="zone-detail">
                  {time
                    ? `${durationLabel(r.dwellMs)} observed in this area (${totalMs > 0 ? pct(r.dwellMs / totalMs) : '—'} of area time).${
                        r.locatedMs === null
                          ? ''
                          : ` ${durationLabel(r.locatedMs)} of it has a reliable floor position${r.locatedShare !== null ? ` (${pct(r.locatedShare)})` : ''}${
                              r.coverage === 'partial' ? ': the camera cuts people off at the frame edge here, so the heat under-shows it.' : '.'
                            }`
                      }`
                    : `${r.visits} recorded visits (${pct(r.share)} of area visits), from ${r.trackerIds} tracker identities. Includes repeat visits; not unique customers.${
                        r.medianStayMs !== null ? ` Typical completed stay ${durationLabel(r.medianStayMs)}.` : ''
                      }`}
                </p>
              )}
            </li>
          )
        })}
      </ul>
    </div>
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

function Overlay({ children }: { children: React.ReactNode }) {
  return (
    <div className="pointer-events-none absolute inset-0 grid place-items-center bg-card/60 p-4">
      <div className="pointer-events-auto max-w-md rounded-lg bg-card/95 px-4 py-3 shadow-sm">{children}</div>
    </div>
  )
}

function mapLabel({ heat, layout, atMs }: CafeMapProps, layer: MapLayer, rows: ZoneRow[]): string {
  if (layer === 'camera') return `Café camera view at ${clockLabel(atMs)}`
  if (layer === 'traffic') {
    if (!heat.journeys) return 'Recorded visits by area: not available'
    return `Recorded visits by area up to ${clockLabel(heat.journeys.timeline.as_of_ms)}: ${rows.map((r) => `${r.label} ${r.visits}`).join(', ')}.`
  }
  const h = heat.heatmap
  if (!h) return 'Where people spent time: not available'
  return `Where people spent time, 0:00 to ${clockLabel(h.included_until_ms)}${layout ? ', over an approximate café layout; the staff side of the counter is hidden' : ''}. Darker, redder areas mean more time.`
}
