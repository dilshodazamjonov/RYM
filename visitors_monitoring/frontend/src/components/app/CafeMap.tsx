import { useEffect, useMemo, useRef, useState } from 'react'
import { Film, Info } from 'lucide-react'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group'
import type { MediaEntry } from '@/data/api/catalog'
import type { HeatmapState } from '@/data/api/useHeatmap'
import { maskedByCounter, trafficAreas, type CafeLayout, type Pt, type Rect, type TrafficArea } from '@/data/layouts/g421'
import { heatCss, heatGradientCss, heatLevel, timeGrid, type TimeGrid } from '@/data/layouts/heatScale'
import { clockLabel, durationLabel } from '@/domain/format'
import { trafficHeadline, zoneRows, type ZoneRow } from '@/domain/zoneTraffic'
import { DEFAULT_MAP_LAYER, type Focus, type MapLayer } from './mapLayer'

export type { Focus, MapLayer } from './mapLayer'

const W = 1920
const H = 1072
const ACCENT = '#cb5510'
/** Zone outlines: thin (CSS px, independent of the map size), dark with a light halo so they read on white and on deep red. */
const LINE = 'rgba(23,48,42,0.78)'
const LINE_ON_CAMERA = 'rgba(255,255,255,0.92)'
const HALO = 'rgba(255,255,255,0.7)'
/** Staff side of the counter: a quiet neutral block, never a heat colour. */
const STAFF_SIDE = '#dfe5e2'
/**
 * The service-counter label sits on the staff-side block, just below its top edge and right next
 * to the customer-side outline: the one place on the map with no heat to cover.
 */
const SERVICE_LABEL_DROP = 0.1

const px = (r: Rect) => ({ x: r.x0 * W, y: r.y0 * H, width: (r.x1 - r.x0) * W, height: (r.y1 - r.y0) * H })
const mid = ([a, b]: readonly [Pt, Pt]): Pt => [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2]
const pct = (v: number) => `${Math.round(v * 100)}%`
const thin = { vectorEffect: 'non-scaling-stroke' as const, fill: 'none' }

/** The four measured areas with where their label sits (the counter's on the heat-free staff-side block). */
function zoneCallouts(layout: CafeLayout): (TrafficArea & { callout: Pt })[] {
  return trafficAreas(layout).map((a) => {
    if (a.zoneId === 'counter') return { ...a, callout: [(layout.counter.x0 + layout.counter.x1) / 2, layout.counter.y0 + SERVICE_LABEL_DROP] as Pt }
    const id = a.zoneId === 'tables' ? 'seating' : a.zoneId
    return { ...a, callout: layout.areas.find((x) => x.id === id)!.callout }
  })
}

/**
 * Reference layout drawn ABOVE the heat: thin rectangular outlines with transparent interiors
 * for Lounge, Seating, Service counter (customer side) and Coffee station, discreet leader lines,
 * and the right entrance as a short line. Nothing here is filled, so the heat stays readable.
 * In Visits by area the same outlines carry the zone's visit count as metadata only.
 */
function ZoneOutlines({
  layout,
  focus,
  selected,
  onCamera,
  partialCounter,
  visits,
}: {
  layout: CafeLayout
  focus: Focus
  selected: string | null
  onCamera: boolean
  partialCounter: boolean
  /** Visits per zone when the Visits by area view is shown (outline metadata, never a fill). */
  visits: Map<string, number> | null
}) {
  const stroke = onCamera ? LINE_ON_CAMERA : LINE
  const t = layout.entrance.threshold
  const gate = mid(t)
  const zones = zoneCallouts(layout)
  return (
    <g data-testid="cafe-layout">
      <g data-testid={visits ? 'traffic-areas' : 'zone-outlines'}>
        {zones.map((z) => {
          const r = px(z.rect)
          const active = selected === z.zoneId || (z.zoneId === 'counter' && focus === 'counter')
          const dashed = z.zoneId === 'counter' && partialCounter
          return (
            <g key={z.zoneId} data-zone={z.zoneId} data-visits={visits?.get(z.zoneId) ?? undefined}>
              {!onCamera && <rect {...r} {...thin} stroke={HALO} strokeWidth={3.5} />}
              <rect
                {...r}
                {...thin}
                stroke={active ? ACCENT : stroke}
                strokeWidth={active ? 2.5 : 1.5}
                strokeDasharray={dashed ? '16 10' : undefined}
                data-area={z.zoneId === 'tables' ? 'seating' : z.zoneId}
                data-outline="true"
                data-testid={dashed ? 'partial-coverage' : undefined}
              />
              {/* Leader line from the label down to the outline (phones hide it with the label text). The
                  counter's label sits right beside its outline and needs none. */}
              {z.zoneId !== 'counter' && <line
                className="max-sm:hidden"
                x1={z.callout[0] * W}
                y1={z.callout[1] * H + 20}
                x2={z.callout[0] * W}
                y2={r.y}
                {...thin}
                stroke={stroke}
                strokeOpacity={0.55}
                strokeWidth={1}
              />}
            </g>
          )
        })}
      </g>
      <line x1={layout.entranceCallout[0] * W} y1={layout.entranceCallout[1] * H + 20} x2={gate[0] * W} y2={gate[1] * H} {...thin} stroke={stroke} strokeOpacity={0.55} strokeWidth={1} />
      <line
        x1={t[0][0] * W}
        y1={t[0][1] * H}
        x2={t[1][0] * W}
        y2={t[1][1] * H}
        {...thin}
        stroke={focus === 'entries' ? ACCENT : onCamera ? '#ffffff' : '#2f5f52'}
        strokeWidth={focus === 'entries' ? 5 : 3}
        strokeLinecap="round"
        data-testid="map-entrance"
        data-focus={focus === 'entries'}
      />
    </g>
  )
}

/**
 * The physical service counter, flush with the lower-left frame edge. It covers the staff side,
 * whose heat is hidden as a drawing mask only (every total keeps it). A quiet neutral block with
 * a thin customer-side edge, so the customer-side heat next to it stays visible.
 */
function Counter({ layout, focus }: { layout: CafeLayout; focus: Focus }) {
  const r = px(layout.counter)
  return (
    <g data-testid="map-counter" data-focus={focus === 'counter'}>
      <rect {...r} fill={STAFF_SIDE} />
      <line x1={r.x + r.width} y1={r.y} x2={r.x + r.width} y2={r.y + r.height} {...thin} stroke={focus === 'counter' ? ACCENT : LINE} strokeWidth={focus === 'counter' ? 2.5 : 1.5} />
      <line x1={r.x} y1={r.y} x2={r.x + r.width} y2={r.y} {...thin} stroke={LINE} strokeOpacity={0.5} strokeWidth={1} />
    </g>
  )
}

/**
 * Time spent: every API cell as its own sharp rectangle on the API's grid, over the whole
 * observed frame including aisles and paths (white = no time, pale yellow → deep red = more time,
 * one scale shared with the legend). Cells under the solid counter are not drawn (drawing mask
 * only); cells the API did not provide are marked as missing.
 */
function HeatCells({ grid, total }: { grid: TimeGrid; total: number }) {
  const cw = W / grid.width
  const ch = H / grid.height
  return (
    <g
      data-testid="heat-cells"
      data-grid={`${grid.width}x${grid.height}`}
      data-total={total}
      data-cells-total={grid.total}
      data-drawn-total={grid.drawnTotal}
      data-masked-total={grid.hiddenTotal}
      data-masked={grid.cells.filter((c) => c.state === 'hidden' && c.value! > 0).length}
      data-heat-cells={grid.counts.heat}
      data-zero-cells={grid.counts.zero}
      data-missing-cells={grid.counts.missing}
      data-max={grid.max}
      shapeRendering="crispEdges"
    >
      <defs>
        <pattern id="rym-missing" width="16" height="16" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
          <rect width="16" height="16" fill="#eceeed" />
          <line x1="0" y1="0" x2="0" y2="16" stroke="#9aa5a1" strokeWidth="4" />
        </pattern>
      </defs>
      {/* Zero is white: the whole grid starts white, then each measured or missing cell is drawn. */}
      <rect x={0} y={0} width={W} height={H} fill="#ffffff" data-testid="heat-zero" />
      {grid.cells.map((c) =>
        c.state === 'heat' ? (
          <rect key={`${c.row}-${c.col}`} x={c.col * cw} y={c.row * ch} width={cw} height={ch} fill={heatCss(c.level)} data-cell={`${c.col},${c.row}`} data-v={c.value!} />
        ) : c.state === 'missing' ? (
          <rect key={`${c.row}-${c.col}`} x={c.col * cw} y={c.row * ch} width={cw} height={ch} fill="url(#rym-missing)" data-cell={`${c.col},${c.row}`} data-missing="true" />
        ) : null,
      )}
    </g>
  )
}

/** Small label style shared by every map label: readable, never a plate over the heat. */
const LABEL =
  'absolute flex -translate-x-1/2 -translate-y-1/2 items-baseline gap-1 rounded border px-1.5 py-px text-[11px] leading-[18px] font-semibold whitespace-nowrap outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50'
const LABEL_IDLE = 'border-black/10 bg-card/90 text-foreground hover:bg-card'
const LABEL_ACTIVE = 'border-[#cb5510] bg-[#cb5510] text-white'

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
  /** Play the recording in the Camera view from this instant (run time); the map's figures do not move. */
  onWatch?: (atMs: number) => void
  /** Set while the Camera view plays the recording (from this run time). */
  watchFromMs?: number | null
  compact?: boolean
  /** Counter visit events at the map's instant (same figure as the "Counter visits" card). */
  counterVisits?: number | null
}

/**
 * Café map in the camera's own perspective (normalised, 1920×1072), one composition:
 * Time spent (default): the API's person-seconds grid over the whole observed frame, one sharp
 * cell per API cell, with the approximate layout as thin outlines above it.
 * Visits by area: the same outlines with each area's recorded visits as a label and a ranked
 * list; no fills, so an area total never looks like a floor position.
 * Camera: the verified recording. A paused frame at the map's instant when it falls inside the
 * recording; "Watch recording" plays it in place (native controls, fullscreen), run time shown
 * with the recording's offset. The neutral counter block hides the staff side.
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
  const layer: MapLayer = wanted === 'camera' && !camera && !cameraMissing ? DEFAULT_MAP_LAYER : wanted
  const inClip = camera ? atMs >= camera.coverage[0] && atMs < camera.coverage[1] : false
  const watchFromMs = props.watchFromMs ?? null
  const watching = layer === 'camera' && camera !== null && watchFromMs !== null
  const onCamera = layer === 'camera' && (inClip || watching)
  const counterVisits = props.counterVisits ?? null
  const rows = useMemo(() => (j ? zoneRows(j, h, layout !== null, counterVisits) : []), [j, h, layout, counterVisits])
  const areas = layout ? trafficAreas(layout) : []
  const counterRow = rows.find((r) => r.zoneId === 'counter')
  const counterArea = areas.find((a) => a.zoneId === 'counter')
  const showTraffic = layer === 'traffic' && j !== null
  const showTime = layer === 'time' && h !== null
  const partialCounter = showTime && counterArea !== undefined && counterRow?.coverage === 'partial'
  const grid = useMemo(
    () => (h ? timeGrid(h, layout ? (c, r) => maskedByCounter(layout, c, r, h.grid.width, h.grid.height) : undefined) : null),
    [h, layout],
  )
  const options: [MapLayer, string][] = [
    ['time', 'Time spent'],
    ['traffic', 'Visits by area'],
    ...(camera || cameraMissing ? ([['camera', 'Camera']] as [MapLayer, string][]) : []),
  ]
  const labelFor = (row: ZoneRow) => (layer === 'time' ? durationLabel(row.dwellMs) : `${row.visits}`)
  const visitsByZone = useMemo(() => (showTraffic ? new Map(rows.map((r) => [r.zoneId, r.visits])) : null), [showTraffic, rows])
  const serviceCallout = layout && counterArea ? zoneCallouts(layout).find((z) => z.zoneId === 'counter')!.callout : null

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
            {layer === 'time' ? 'Where people spent time' : layer === 'camera' ? 'Café camera' : 'Visits by area'}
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
          className={options.length === 3 ? 'w-[360px] max-w-full' : 'w-[260px] max-w-full'}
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
          {onCamera && camera && (watching ? <CameraPlayer media={camera} fromMs={watchFromMs} /> : <CameraFrame media={camera} atMs={atMs} />)}
          <svg
            viewBox={`0 0 ${W} ${H}`}
            preserveAspectRatio="xMidYMid meet"
            className={cn('absolute inset-0 size-full', watching && 'pointer-events-none')}
            role="img"
            aria-label={mapLabel(props, layer, rows)}
          >
            {showTime && grid && <HeatCells grid={grid} total={h.total_person_seconds} />}
            {layout && !onCamera && <Counter layout={layout} focus={focus} />}
            {layout && (
              <ZoneOutlines layout={layout} focus={focus} selected={selected} onCamera={onCamera} partialCounter={partialCounter} visits={visitsByZone} />
            )}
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
                    className={cn(LABEL, selected === zoneId ? LABEL_ACTIVE : LABEL_IDLE)}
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
                className={cn(LABEL, focus === 'entries' ? LABEL_ACTIVE : LABEL_IDLE)}
                data-testid="map-label-entrance"
              >
                Right entrance
              </button>
              {serviceCallout && (
                <button
                  type="button"
                  style={{ left: `${serviceCallout[0] * 100}%`, top: `${serviceCallout[1] * 100}%` }}
                  aria-pressed={focus === 'counter'}
                  aria-label={counterRow ? `Service counter: ${counterRow.visits} recorded visits${partialCounter ? ', partly out of view' : ''}` : 'Service counter'}
                  onClick={() => select('counter')}
                  className={cn(LABEL, 'flex-col items-center gap-0', focus === 'counter' ? LABEL_ACTIVE : LABEL_IDLE)}
                  data-testid="map-label-counter"
                  data-visits={counterRow?.visits}
                >
                  <span className="max-sm:hidden">Service counter</span>
                  <span className="flex items-baseline gap-1">
                    {counterRow && (
                      <span className="tnum">
                        <span className="font-bold" data-testid="map-counter-visits">
                          {counterRow.visits}
                        </span>{' '}
                        visits
                      </span>
                    )}
                  </span>
                  {partialCounter && (
                    <span className={cn('text-[10px] leading-3 font-medium max-sm:hidden', focus === 'counter' ? 'text-white/85' : 'text-muted-foreground')} data-testid="partial-coverage-label">
                      Partly out of view
                    </span>
                  )}
                </button>
              )}
              <span
                aria-hidden="true"
                style={{ left: `${((layout.counter.x0 + layout.counter.x1) / 2) * 100}%`, top: `${(layout.counter.y1 - 0.07) * 100}%` }}
                className="pointer-events-none absolute -translate-x-1/2 -translate-y-1/2 text-[10px] font-medium whitespace-nowrap text-[#4f6660] max-sm:hidden"
                data-testid="map-staff-side"
              >
                Staff side
              </span>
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
                      The recording covers {clockLabel(camera.coverage[0])}–{clockLabel(camera.coverage[1])} of this camera; this view is at {clockLabel(atMs)}.
                    </p>
                    {onWatch && (
                      <Button size="sm" onClick={() => onWatch(camera.coverage[0])} data-testid="watch-recording">
                        <Film data-icon="inline-start" />
                        Watch recording
                      </Button>
                    )}
                  </>
                ) : (
                  <p>The café recording is not available here.</p>
                )}
              </div>
            </Overlay>
          )}
          {layer === 'camera' && onCamera && !watching && camera && onWatch && (
            <div className="absolute right-3 bottom-3">
              <Button size="sm" className="shadow-sm" onClick={() => onWatch(atMs)} data-testid="watch-recording">
                <Film data-icon="inline-start" />
                Watch from {clockLabel(atMs)}
              </Button>
            </div>
          )}
        </div>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-1 text-[13px] text-muted-foreground">
        {showTraffic ? (
          <span data-testid="traffic-legend">Labels: recorded visits per area, not positions</span>
        ) : showTime && h.total_person_seconds > 0 ? (
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
            <div className="flex items-center gap-2" aria-hidden="true" data-testid="heat-legend">
              <span>Less time</span>
              <span className="h-2.5 w-28 rounded-[3px] border border-black/10 sm:w-32" style={{ background: heatGradientCss() }} />
              <span>More time</span>
            </div>
            {showTime && grid && grid.counts.missing > 0 && (
              <span className="flex items-center gap-1.5" data-testid="heat-missing-legend">
                <span
                  aria-hidden="true"
                  className="inline-block size-3 rounded-[3px] border border-black/10 bg-[repeating-linear-gradient(45deg,#9aa5a1_0_2px,#eceeed_2px_5px)]"
                />
                No data
              </span>
            )}
            {partialCounter && (
              <span className="flex items-center gap-1.5" data-testid="partial-coverage-legend">
                <span aria-hidden="true" className="inline-block size-3 rounded-[3px] border-2 border-dashed border-[#24473f]/60" />
                Partly out of view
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
              : `Measured: time spent at each spot of the camera view, one square per grid cell. White means no time was recorded there. Only time with a reliable floor position is drawn.${
                  partialCounter ? ' The counter is partly out of view: some visits there have no reliable position and are not drawn.' : ''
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
                  <span className="block h-full rounded-full" style={{ width: `${max > 0 ? (v / max) * 100 : 0}%`, background: time ? heatCss(level) : '#5f7d75' }} />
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

/** The recording playing in place (it never moves the map's figures). Run time = offset + video time. */
function CameraPlayer({ media, fromMs }: { media: MediaEntry; fromMs: number }) {
  const ref = useRef<HTMLVideoElement>(null)
  const [runMs, setRunMs] = useState(fromMs)
  useEffect(() => {
    const v = ref.current
    if (!v) return
    const start = () => {
      v.currentTime = Math.max(0, Math.min((fromMs - media.offsetMs) / 1000, (v.duration || media.durationMs / 1000) - 0.05))
      void v.play().catch(() => {})
    }
    if (v.readyState >= 1) start()
    else v.addEventListener('loadedmetadata', start, { once: true })
    return () => v.removeEventListener('loadedmetadata', start)
  }, [fromMs, media])
  return (
    <>
      <video
        ref={ref}
        src={`/local-media/${media.file}`}
        controls
        muted
        playsInline
        preload="auto"
        onTimeUpdate={(e) => setRunMs(media.offsetMs + e.currentTarget.currentTime * 1000)}
        className="absolute inset-0 size-full bg-black object-fill"
        aria-label={`Café camera recording, ${clockLabel(media.coverage[0])}–${clockLabel(media.coverage[1])}`}
        data-testid="map-camera-player"
        data-offset={media.offsetMs}
      />
      <span className="tnum pointer-events-none absolute top-2 right-2 rounded-md bg-black/65 px-2 py-0.5 text-xs font-semibold text-white" data-testid="camera-run-time">
        {clockLabel(runMs)}
      </span>
    </>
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
  return `Where people spent time, 0:00 to ${clockLabel(h.included_until_ms)}${layout ? ', over an approximate café layout; the staff side of the counter is hidden' : ''}. Darker, redder squares mean more time; white means none.`
}
