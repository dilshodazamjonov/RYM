import { catalogEntry } from '@/data/api/catalog'
import type { LoadedRun } from '@/data/types'

/** "5 min", "2 min", "45 s": the length of what was recorded or replayed. */
export function lengthLabel(ms: number): string {
  if (ms <= 0) return ''
  return ms >= 60_000 ? `${Math.max(1, Math.round(ms / 60_000))} min` : `${Math.round(ms / 1000)} s`
}

/** Short source label: what the data is and where it comes from, with its length. */
export function sourceLabel(sourceKind: string, run: LoadedRun | null): string {
  const base =
    sourceKind === 'sample'
      ? 'Table sample · Illustrated'
      : sourceKind === 'contract'
        ? 'Table sample · Producer file'
        : (catalogEntry(run?.runId)?.label ?? (run ? `${run.tables.length ? 'Tables' : 'Visitors'} · Recorded` : 'Recorded'))
  const length = run ? lengthLabel(run.durationMs) : ''
  return length ? `${base} · ${length}` : base
}
