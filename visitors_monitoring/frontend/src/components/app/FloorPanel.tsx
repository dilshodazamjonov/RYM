import { AlertCircle, Eye, EyeOff, UserRound } from 'lucide-react'
import { cn } from '@/lib/utils'
import { tableKey } from '@/domain/events'
import { STATE_LABEL, tableName, tableNumber } from '@/domain/format'
import { useSession } from '@/state/session'
import { FloorMap, type MapTable } from './FloorMap'
import { buildMapTables } from './mapTables'
import { TONE_CLASSES, type Tone } from './status'

const LEGEND: { tone: Tone; label: string }[] = [
  { tone: 'good', label: 'Occupied' },
  { tone: 'free', label: 'Available' },
  { tone: 'check', label: 'Check table' },
  { tone: 'progress', label: 'In progress' },
  { tone: 'unknown', label: 'Review or unknown' },
]

export function Legend({ className }: { className?: string }) {
  return (
    <ul className={cn('flex flex-wrap items-center gap-x-5 gap-y-1.5 text-sm text-muted-foreground', className)} aria-label="Map legend">
      {LEGEND.map((l) => (
        <li key={l.tone} className="flex items-center gap-2">
          <span aria-hidden="true" className={cn('size-3 rounded-full border-[1.5px]', TONE_CLASSES[l.tone].fill, TONE_CLASSES[l.tone].edge)} />
          {l.label}
        </li>
      ))}
    </ul>
  )
}

function ToneIcon({ badge }: { badge: MapTable['badge'] }) {
  if (badge === 'alert') return <AlertCircle aria-hidden="true" className="size-4" />
  if (badge === 'progress') return <UserRound aria-hidden="true" className="size-4" />
  if (badge === 'review') return <Eye aria-hidden="true" className="size-4" />
  if (badge === 'camera') return <EyeOff aria-hidden="true" className="size-4" />
  return null
}

/** Schematic list for sources without verified floor geometry. */
export function SchematicTables({
  tables,
  heat,
  selectedTableId,
  onSelect,
}: {
  tables: MapTable[]
  heat?: Record<string, number | null>
  selectedTableId: string | null
  onSelect: (id: string) => void
}) {
  const { run, projection } = useSession()
  return (
    <ul className="grid grid-cols-[repeat(auto-fill,minmax(150px,1fr))] gap-3" aria-label="Tables (schematic, not to scale)">
      {tables.map((t) => {
        const meta = run?.tables.find((m) => m.tableId === t.tableId)
        const view = run && projection ? projection.tables.get(tableKey(run.runId, run.cameraId, t.tableId)) : undefined
        const cls = TONE_CLASSES[t.tone]
        const isHeat = heat !== undefined
        const value = isHeat ? (heat[t.tableId] ?? null) : null
        const interactive = isHeat || t.actionable
        const content = (
          <>
            <span className="flex items-start justify-between gap-2">
              <span className={cn('tnum text-[28px] leading-none font-bold tracking-[-0.04em]', !isHeat && cls.text)}>
                {tableNumber(t.tableId)}
              </span>
              {!isHeat && (
                <span className={cls.text}>
                  <ToneIcon badge={t.badge} />
                </span>
              )}
            </span>
            <span className="text-sm text-muted-foreground">{meta?.zone ?? 'Zone not mapped'}</span>
            <span className={cn('text-[13px] font-semibold', !isHeat && cls.text)}>
              {isHeat ? (value === null ? 'No observed time' : `${value}% occupied`) : t.label}
            </span>
            {!isHeat && view?.state === 'unknown' && (
              <span className="text-xs text-muted-foreground">State: {STATE_LABEL.unknown}</span>
            )}
          </>
        )
        const base = cn(
          'flex h-full w-full flex-col gap-1.5 rounded-xl border-[1.5px] p-3.5 text-left transition-[border-color,box-shadow] duration-150',
          isHeat ? 'border-border bg-card' : cn(cls.soft, cls.edge),
          selectedTableId === t.tableId && 'shadow-[0_0_0_2px_var(--ring)]',
          interactive && 'hover:border-ring/60',
        )
        return (
          <li key={t.tableId} data-testid={`map-${t.tableId}`} data-state={view?.state ?? 'unknown'} data-occupancy={isHeat ? String(value) : undefined}>
            {interactive ? (
              <button
                type="button"
                className={base}
                aria-pressed={selectedTableId === t.tableId}
                aria-label={`${tableName(t.tableId)}, ${isHeat ? (value === null ? 'no observed time' : `${value}% occupied`) : (t.a11yLabel ?? t.label)}`}
                onClick={() => onSelect(t.tableId)}
              >
                {content}
              </button>
            ) : (
              <div className={base}>{content}</div>
            )}
          </li>
        )
      })}
    </ul>
  )
}

/** Status floor: illustrative map for the sample shift, schematic otherwise. */
export function StatusFloor({ className, mapClassName }: { className?: string; mapClassName?: string }) {
  const { run, projection, selectedTableId, selectTable } = useSession()
  if (!run || !projection) return null
  const tables = buildMapTables(run, projection)
  const onSelect = (id: string) => selectTable(selectedTableId === id ? null : id)
  return (
    <div className={cn('flex min-h-0 flex-col gap-3', className)}>
      {run.layout ? (
        <FloorMap
          layout={run.layout}
          tables={tables}
          selectedTableId={selectedTableId}
          onSelect={onSelect}
          ariaLabel={`${run.layout.label}. Tables needing attention are buttons.`}
          className={cn('h-auto w-full', mapClassName)}
        />
      ) : (
        <SchematicTables tables={tables} selectedTableId={selectedTableId} onSelect={onSelect} />
      )}
    </div>
  )
}
