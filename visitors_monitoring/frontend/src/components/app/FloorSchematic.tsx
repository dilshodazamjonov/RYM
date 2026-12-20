/**
 * Stage 8F: the dining hall as a clean architectural floor plan for Floor tasks and the shift
 * replay. Tables are placed from the run's configured inventory (camera table outlines) where
 * available, else from the layout, else in a row. States follow the replay: available, occupied,
 * needs cleaning, in progress, and a brief "completed" confirmation after "Mark as cleaned".
 * Selecting a table selects its task and vice versa (the session's selected table).
 */
import { tableKey } from '@/domain/events'
import { isEnded } from '@/domain/projection'
import { tableName } from '@/domain/format'
import { cn } from '@/lib/utils'
import { useSession } from '@/state/session'

type FloorState = 'available' | 'occupied' | 'needs_cleaning' | 'in_progress' | 'completed' | 'unknown'

const STYLE: Record<FloorState, { fill: string; stroke: string; label: string; text: string }> = {
  available: { fill: '#ffffff', stroke: '#9aa7a2', label: 'Available', text: '#4b5a55' },
  occupied: { fill: '#e4f3ea', stroke: '#5fa57f', label: 'Occupied', text: '#2f6b4a' },
  needs_cleaning: { fill: '#fdebc6', stroke: '#df9420', label: 'Needs cleaning', text: '#8a5208' },
  in_progress: { fill: '#e3ecfa', stroke: '#5c87c8', label: 'In progress', text: '#2f4f86' },
  completed: { fill: '#cdeedb', stroke: '#2e8c58', label: 'Completed', text: '#1f6640' },
  unknown: { fill: '#f4f6f5', stroke: '#b8c2be', label: 'Not visible', text: '#6b7975' },
}
const LEGEND: FloorState[] = ['available', 'occupied', 'needs_cleaning', 'in_progress', 'completed']
/** How long (replay time) a staff completion shows as the green confirmation. */
const CONFIRM_MS = 10_000

// Floor plan frame (SVG units) and the area tables are placed in.
const W = 1000
const H = 620
const AREA = { x: 250, y: 70, w: 700, h: 320 }

interface Placed {
  tableId: string
  x: number
  y: number
  w: number
  h: number
}

function place(ids: string[], outlines: Map<string, [number, number][]>): Placed[] {
  const boxes = ids.map((id) => {
    const o = outlines.get(id)
    if (!o?.length) return null
    const xs = o.map((p) => p[0])
    const ys = o.map((p) => p[1])
    return { id, x0: Math.min(...xs), x1: Math.max(...xs), y0: Math.min(...ys), y1: Math.max(...ys) }
  })
  const known = boxes.filter((b): b is NonNullable<typeof b> => b !== null)
  if (known.length === ids.length && known.length > 0) {
    const minX = Math.min(...known.map((b) => b.x0))
    const maxX = Math.max(...known.map((b) => b.x1))
    const minY = Math.min(...known.map((b) => b.y0))
    const maxY = Math.max(...known.map((b) => b.y1))
    const sx = AREA.w / Math.max(maxX - minX, 0.2)
    const sy = AREA.h / Math.max(maxY - minY, 0.2)
    return known.map((b) => {
      const w = Math.min(Math.max((b.x1 - b.x0) * sx, 110), 190)
      const h = Math.min(Math.max((b.y1 - b.y0) * sy, 76), 120)
      const cx = AREA.x + ((b.x0 + b.x1) / 2 - minX) * sx
      const cy = AREA.y + ((b.y0 + b.y1) / 2 - minY) * sy
      return { tableId: b.id, x: cx - w / 2, y: cy - h / 2, w, h }
    })
  }
  // No configured positions: one tidy row.
  const step = AREA.w / Math.max(ids.length, 1)
  return ids.map((id, i) => ({ tableId: id, x: AREA.x + i * step + (step - 130) / 2, y: AREA.y + AREA.h / 2 - 45, w: 130, h: 90 }))
}

function Building() {
  return (
    <g aria-hidden="true">
      {/* Walls with the entrance gap on the right. */}
      <path d={`M ${W - 20} 380 V 20 H 20 V ${H - 20} H ${W - 20} V 470`} fill="none" stroke="#c9d2ce" strokeWidth="3" />
      <line x1={W - 20} y1="388" x2={W - 70} y2="462" stroke="#2f4f46" strokeWidth="3" strokeLinecap="round" />
      <text x={W - 34} y="372" textAnchor="end" fontSize="20" fill="#6b7975">
        Entrance
      </text>
      {/* Window side. */}
      <line x1="250" y1="20" x2={W - 120} y2="20" stroke="#c9d2ce" strokeWidth="7" strokeDasharray="56 8" />
      <text x="600" y="50" textAnchor="middle" fontSize="20" fill="#6b7975">
        Window
      </text>
      {/* Service counter, staff side. */}
      <rect x="20" y="420" width="190" height="180" fill="#e3e8e6" stroke="#c9d2ce" strokeWidth="1.5" />
      <text x="115" y="505" textAnchor="middle" fontSize="20" fill="#5b6a65">
        Service counter
      </text>
    </g>
  )
}

export function FloorSchematic({ className }: { className?: string }) {
  const { run, projection, clock, selectedTableId, selectTable } = useSession()
  const tables = run?.tables ?? []
  const outlines = new Map((run?.geometry?.tables ?? []).map((t) => [t.tableId, t.outline]))
  if (run?.layout && outlines.size === 0) {
    for (const t of run.layout.tables) {
      const x = t.x / run.layout.width
      const y = t.y / run.layout.height
      outlines.set(t.tableId, [[x - 0.05, y - 0.04], [x + 0.05, y + 0.04]])
    }
  }
  const placed = place(
    tables.map((t) => t.tableId),
    outlines,
  )
  const stateOf = (tableId: string): FloorState => {
    if (!run || !projection) return 'unknown'
    const incidents = projection.incidents.filter((i) => i.tableId === tableId)
    const open = incidents.find((i) => !isEnded(i.status))
    if (open) {
      if (open.status === 'acknowledged' || open.status === 'awaiting_verification') return 'in_progress'
      return 'needs_cleaning'
    }
    const done = incidents.filter((i) => i.status === 'completed').at(-1)
    if (done?.completedAtMs != null && clock.atMs >= done.completedAtMs && clock.atMs - done.completedAtMs <= CONFIRM_MS) return 'completed'
    const view = projection.tables.get(tableKey(run.runId, run.cameraId, tableId))
    const state = view?.state ?? 'unknown'
    if (state === 'occupied') return 'occupied'
    if (state === 'clear' || done) return 'available'
    if (state === 'dirty') return 'needs_cleaning'
    return 'unknown'
  }
  return (
    <div className={cn('flex h-full w-full flex-col gap-3 bg-card p-4', className)} data-testid="floor-schematic">
      <span className="self-start rounded-md bg-secondary px-2 py-1 text-xs font-medium text-muted-foreground" data-testid="footage-provenance">
        Dining hall · Simulated task
      </span>
      <svg viewBox={`0 0 ${W} ${H}`} className="min-h-0 w-full flex-1" role="group" aria-label="Dining hall floor plan. Tables are buttons.">
        <rect x="0" y="0" width={W} height={H} fill="#ffffff" />
        <Building />
        {placed.length === 0 && (
          <text x={AREA.x + AREA.w / 2} y={AREA.y + AREA.h / 2} textAnchor="middle" fontSize="16" fill="#6b7975">
            No monitored tables on this recording
          </text>
        )}
        {placed.map((p) => {
          const st = stateOf(p.tableId)
          const s = STYLE[st]
          const selected = selectedTableId === p.tableId
          const num = p.tableId.replace(/^\D+/, '').padStart(2, '0')
          return (
            <g
              key={p.tableId}
              role="button"
              tabIndex={0}
              aria-pressed={selected}
              aria-label={`${tableName(p.tableId)}: ${s.label}`}
              data-testid={`floor-table-${p.tableId}`}
              data-state={st}
              data-selected={selected || undefined}
              className="cursor-pointer outline-none"
              onClick={() => selectTable(selected ? null : p.tableId)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' || e.key === ' ') {
                  e.preventDefault()
                  selectTable(selected ? null : p.tableId)
                }
              }}
            >
              {selected && <rect x={p.x - 7} y={p.y - 7} width={p.w + 14} height={p.h + 14} rx="6" fill="none" stroke="#173b33" strokeWidth="2.5" />}
              <rect
                x={p.x}
                y={p.y}
                width={p.w}
                height={p.h}
                rx="4"
                fill={s.fill}
                stroke={s.stroke}
                strokeWidth={st === 'needs_cleaning' ? 3 : 1.6}
                strokeDasharray={st === 'unknown' ? '6 5' : undefined}
                style={{ transition: 'fill 250ms ease, stroke 250ms ease' }}
              />
              <text x={p.x + p.w / 2} y={p.y + p.h / 2 + 2} textAnchor="middle" fontSize="40" fontWeight="700" fill={s.text}>
                {num}
              </text>
              <text x={p.x + p.w / 2} y={p.y + p.h / 2 + 32} textAnchor="middle" fontSize="18" fill={s.text}>
                {s.label}
              </text>
            </g>
          )
        })}
      </svg>
      <ul className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[13px] text-muted-foreground" aria-label="Table states">
        {LEGEND.map((k) => (
          <li key={k} className="flex items-center gap-1.5">
            <span aria-hidden="true" className="size-3 rounded-[3px] border" style={{ background: STYLE[k].fill, borderColor: STYLE[k].stroke }} />
            {STYLE[k].label}
          </li>
        ))}
      </ul>
    </div>
  )
}
