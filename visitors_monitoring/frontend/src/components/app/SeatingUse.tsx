import { useState } from 'react'
import { Empty, EmptyDescription, EmptyHeader, EmptyTitle } from '@/components/ui/empty'
import { catalogEntry } from '@/data/api/catalog'
import { clockLabel, durationLabel, tableName } from '@/domain/format'
import { useSession } from '@/state/session'
import { FloorMap } from './FloorMap'
import { SchematicTables } from './FloorPanel'
import { buildMapTables } from './mapTables'

/** Table utilization: share of observed time each table was occupied. */
export function SeatingUse() {
  const { run, projection, metrics } = useSession()
  const [focus, setFocus] = useState<string | null>(null)
  if (!run || !projection || !metrics) return null
  const heat = Object.fromEntries(metrics.utilization.entries.map((e) => [e.tableId, e.pct]))
  const tables = buildMapTables(run, projection)
  const lowest = [...metrics.utilization.entries].filter((e) => e.pct !== null).sort((a, b) => (a.pct ?? 0) - (b.pct ?? 0))[0]
  const selectedId = focus ?? lowest?.tableId ?? null
  const selected = metrics.utilization.entries.find((e) => e.tableId === selectedId)
  const zone = run.tables.find((t) => t.tableId === selectedId)?.zone
  const illustrative = metrics.utilization.provenance === 'illustrative'
  const unvalidated = catalogEntry(run.runId)?.unvalidatedTables === true
  if (run.tables.length === 0) {
    return (
      <section aria-labelledby="seating-title" className="flex min-h-0 flex-col gap-3 rounded-2xl border bg-card p-5">
        <h2 id="seating-title" className="text-[21px] font-bold tracking-[-0.02em]">
          Seating use
        </h2>
        <Empty className="border border-dashed py-8" data-testid="seating-empty">
          <EmptyHeader>
            <EmptyTitle>No tables on camera {run.cameraId}</EmptyTitle>
            <EmptyDescription>
              Seating use needs table-pipeline events for this camera. Visitor movement is a separate heatmap, which the backend does not
              provide yet.
            </EmptyDescription>
          </EmptyHeader>
        </Empty>
      </section>
    )
  }

  return (
    <section aria-labelledby="seating-title" className="flex min-h-0 flex-col gap-3 rounded-2xl border bg-card p-5">
      <div className="flex items-baseline justify-between gap-3">
        <h2 id="seating-title" className="text-[21px] font-bold tracking-[-0.02em]">
          Seating use
        </h2>
        <p className="text-sm text-muted-foreground" data-testid="seating-provenance">
          {illustrative
            ? 'Time occupied, illustrative'
            : unvalidated
              ? `Unvalidated camera inference · diagnostic only · API at ${clockLabel(metrics.snapshotAsOfMs ?? 0)}`
              : metrics.utilization.provenance === 'api'
              ? `Observed occupancy, unknown time excluded · API at ${clockLabel(metrics.snapshotAsOfMs ?? 0)}`
              : 'Share of observed time occupied'}
        </p>
      </div>
      <div className="min-h-0 flex-1">
        {run.layout ? (
          <FloorMap
            layout={run.layout}
            tables={tables}
            heat={heat}
            selectedTableId={selectedId}
            onSelect={setFocus}
            ariaLabel="Seating use by table. Select a table for details."
            className="h-auto max-h-[330px] w-full"
          />
        ) : (
          <SchematicTables tables={tables} heat={heat} selectedTableId={selectedId} onSelect={setFocus} />
        )}
      </div>
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 border-t pt-3" aria-live="polite">
        {selected ? (
          <p className="tnum text-[15px] font-bold text-brand">
            {tableName(selected.tableId)} · {selected.pct === null ? 'no observed time yet' : `${selected.pct}% occupied`}
            <span className="ml-2 font-normal text-muted-foreground">
              {zone ? `${zone}` : ''}
              {!illustrative && selected.observedMs > 0 ? ` · over ${durationLabel(selected.observedMs)} observed` : ''}
            </span>
          </p>
        ) : (
          <p className="text-sm text-muted-foreground">No table data for this camera.</p>
        )}
        <p className="text-[13px] text-muted-foreground">Low use alone does not mean a poor location.</p>
      </div>
    </section>
  )
}
