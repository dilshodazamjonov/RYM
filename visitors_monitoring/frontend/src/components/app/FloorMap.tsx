import { useId, type KeyboardEvent } from 'react'
import { tableName, tableNumber } from '@/domain/format'
import type { FloorLayout, LayoutTable } from '@/data/types'
import { TONE_SVG, type Tone } from './status'

export interface MapTable {
  tableId: string
  tone: Tone
  /** Short visible status, e.g. "Needs clearing". */
  label: string
  /** Fuller accessible description, including the table state. */
  a11yLabel?: string
  actionable: boolean
  badge?: 'alert' | 'progress' | 'review' | 'camera'
}

interface FloorMapProps {
  layout: FloorLayout
  tables: MapTable[]
  /** Heat mode: percentage per table (null = no observed time). */
  heat?: Record<string, number | null>
  selectedTableId: string | null
  onSelect: (tableId: string) => void
  ariaLabel: string
  className?: string
}

const INK = '#152f2d'
const SECONDARY = '#566d69'
const GREEN = '#00634f'

function heatFill(v: number | null): [string, string, string] {
  if (v === null) return ['#eef1ef', '#adbbb6', SECONDARY]
  if (v >= 80) return ['#0b604e', '#0b604e', '#ffffff']
  if (v >= 65) return ['#2f785f', '#2f785f', '#ffffff']
  if (v >= 50) return ['#9dceb6', '#5f9e86', INK]
  if (v >= 30) return ['#c7e5d3', '#7fb39c', INK]
  return ['#eef5f0', '#9cbcae', INK]
}

function Plant({ x, y, scale = 1 }: { x: number; y: number; scale?: number }) {
  const leaves = ['#679480', '#88ad8d', '#3c7861']
  return (
    <g transform={`translate(${x} ${y}) scale(${scale})`} aria-hidden="true">
      <circle r="20" fill="#efe6d5" stroke="#cdbea8" strokeWidth="2" />
      <circle r="15" fill="#b4b09b" />
      {Array.from({ length: 7 }, (_, i) => (
        <path key={i} transform={`rotate(${i * 51})`} d="M0 2 Q-12 -9 0 -24Q11 -9 0 2Z" fill={leaves[i % 3]} />
      ))}
    </g>
  )
}

function Room() {
  return (
    <g aria-hidden="true">
      <path d="M23 364V24H735V436H180 M23 420v16h29" stroke="#b4c2bb" strokeWidth="5" fill="none" strokeLinecap="round" strokeLinejoin="round" />
      {[0, 1, 2, 3].map((c) => {
        const l = 146 + 142 * c
        return (
          <g key={c}>
            <rect x={l} y="19" width="111" height="10" rx="3" fill="#e1f4fb" stroke="#9ab5bb" strokeWidth="1.7" />
            <path d={`M${l} 24L${l + 110} 24`} stroke="#95adbc" strokeWidth="1" />
          </g>
        )
      })}
      <rect x="41" y="85" width="65" height="234" rx="10" fill="#e4e7de" stroke="#c8d0c5" strokeWidth="1.4" />
      <rect x="49" y="91" width="12" height="221" rx="4" fill="#d3d8cc" />
      <rect x="55" y="102" width="37" height="28" rx="4" fill="#f7f8f6" stroke="#a5b0a6" />
      <rect x="61" y="107" width="25" height="16" rx="2" fill="#bdc8bd" />
      <text transform="translate(81 206) rotate(-90)" textAnchor="middle" fontSize="13" fontWeight="700" fill={SECONDARY} letterSpacing="2">
        Counter
      </text>
      <Plant x={72} y={53} />
      <Plant x={698} y={305} />
      <Plant x={698} y={166} />
      <path d="M118 81L118 328" stroke="#dce3dd" strokeWidth="2" />
      <path d="M15 392h53m-9-8 9 8-9 8" stroke={GREEN} strokeWidth="2.6" fill="none" strokeLinecap="round" strokeLinejoin="round" />
      <text x="36" y="372" fontSize="14" fontWeight="700" fill={GREEN}>
        Entry
      </text>
    </g>
  )
}

function Badge({ kind, ink }: { kind: NonNullable<MapTable['badge']>; ink: string }) {
  const fill = kind === 'alert' ? '#cb5510' : ink
  return (
    <g transform="translate(31 -30)" aria-hidden="true">
      <circle r="12" fill={fill} stroke="#ffffff" strokeWidth="2" />
      {kind === 'alert' && (
        <text y="6" textAnchor="middle" fontSize="16" fontWeight="700" fill="#ffffff">
          !
        </text>
      )}
      {kind === 'progress' && (
        <path transform="translate(-7 -7) scale(0.58)" d="M16 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0M4 21v-2a6 6 0 0 1 6-6h4a6 6 0 0 1 6 6v2" stroke="#fff" strokeWidth="2.4" fill="none" strokeLinecap="round" />
      )}
      {kind === 'review' && (
        <path transform="translate(-7 -7) scale(0.58)" d="M2 12Q12-4 22 12Q12 28 2 12M15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0" stroke="#fff" strokeWidth="2.4" fill="none" />
      )}
      {kind === 'camera' && (
        <path transform="translate(-7 -7) scale(0.58)" d="M3 3l18 18M10.6 5.1A10 10 0 0 1 22 12a14 14 0 0 1-2.2 3M6.6 6.6A14 14 0 0 0 2 12s4 7 10 7a9 9 0 0 0 5.4-1.6" stroke="#fff" strokeWidth="2.4" fill="none" strokeLinecap="round" />
      )}
    </g>
  )
}

function TableShape({
  spec,
  colors,
  chairFill,
  text,
  fontSize,
  selected,
  ringColor,
  pulse,
}: {
  spec: LayoutTable
  colors: [string, string, string]
  chairFill: string
  text: string
  fontSize: number
  selected: boolean
  ringColor: string
  pulse: boolean
}) {
  const [fill, edge, ink] = colors
  const chairs = spec.seats === 2 ? [0, 180] : [0, 90, 180, 270]
  return (
    <>
      {chairs.map((deg) => (
        <rect key={deg} transform={`rotate(${deg})`} x="-19" y="-54" width="38" height="15" rx="6" fill={chairFill} stroke={edge} strokeWidth="1.6" />
      ))}
      {pulse && (
        <rect className="map-pulse" x="-46" y="-46" width="92" height="92" rx="22" fill="none" stroke={edge} strokeWidth="3" />
      )}
      <rect
        className="map-ring"
        x="-60"
        y="-60"
        width="120"
        height="120"
        rx="20"
        fill="none"
        stroke={ringColor}
        strokeWidth="2.7"
        opacity={selected ? 1 : 0}
      />
      {spec.shape === 'round' ? (
        <circle r="36" fill={fill} stroke={edge} strokeWidth="1.8" className="map-fill" />
      ) : (
        <rect x="-36" y="-36" width="72" height="72" rx="13" fill={fill} stroke={edge} strokeWidth="1.8" className="map-fill" />
      )}
      <text y={fontSize * 0.34} textAnchor="middle" fontSize={fontSize} fontWeight="700" fill={ink} letterSpacing="-0.6" className="tnum">
        {text}
      </text>
    </>
  )
}

export function FloorMap({ layout, tables, heat, selectedTableId, onSelect, ariaLabel, className }: FloorMapProps) {
  const byId = new Map(tables.map((t) => [t.tableId, t]))
  const patternId = `floor-dots-${useId().replace(/:/g, '')}`
  const onKey = (e: KeyboardEvent, id: string) => {
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault()
      onSelect(id)
    }
  }
  return (
    <svg
      viewBox={`0 0 ${layout.width} ${layout.height}`}
      role="group"
      aria-label={ariaLabel}
      className={className}
      style={{ fontFamily: 'inherit' }}
    >
      <rect width={layout.width} height={layout.height} rx="16" fill="#f6f7f3" />
      <pattern id={patternId} width="16" height="16" patternUnits="userSpaceOnUse">
        <circle cx="4" cy="4" r="1" fill="#d8dfda" />
      </pattern>
      <rect width={layout.width} height={layout.height} rx="16" fill={`url(#${patternId})`} />
      <Room />
      {layout.tables.map((spec) => {
        const t = byId.get(spec.tableId)
        const selected = selectedTableId === spec.tableId
        const isHeat = heat !== undefined
        const value = isHeat ? (heat[spec.tableId] ?? null) : null
        const colors = isHeat ? heatFill(value) : TONE_SVG[t?.tone ?? 'unknown']
        const interactive = isHeat || (t?.actionable ?? false)
        const label = isHeat
          ? `${tableName(spec.tableId)}, ${value === null ? 'no observed time' : `${value}% occupied`}`
          : `${tableName(spec.tableId)}, ${t?.a11yLabel ?? t?.label ?? 'Unknown'}`
        const body = (
          <TableShape
            spec={spec}
            colors={colors}
            chairFill={isHeat ? '#e1eae4' : colors[0]}
            text={isHeat ? (value === null ? '—' : `${value}%`) : tableNumber(spec.tableId)}
            fontSize={isHeat ? 17 : 21}
            selected={selected && (isHeat || (t?.actionable ?? false))}
            ringColor={isHeat ? GREEN : colors[1]}
            pulse={!isHeat && t?.badge === 'alert'}
          />
        )
        return (
          <g key={spec.tableId} transform={`translate(${spec.x} ${spec.y})`}>
            {interactive ? (
              <g
                role="button"
                tabIndex={0}
                aria-label={label}
                aria-pressed={selected}
                data-testid={`map-${spec.tableId}`}
                className="map-table cursor-pointer outline-none"
                onClick={() => onSelect(spec.tableId)}
                onKeyDown={(e) => onKey(e, spec.tableId)}
              >
                <rect x="-62" y="-62" width="124" height="124" rx="22" fill="transparent" className="map-focus" />
                {body}
                {!isHeat && t?.badge && <Badge kind={t.badge} ink={colors[2]} />}
              </g>
            ) : (
              <g data-testid={`map-${spec.tableId}`} aria-label={label} role="img">
                {body}
                {!isHeat && t?.badge && <Badge kind={t.badge} ink={colors[2]} />}
              </g>
            )}
          </g>
        )
      })}
    </svg>
  )
}
