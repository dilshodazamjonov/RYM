/**
 * Manager Overview: business figures and plain-language insights derived from one run's existing
 * API answers (analytics snapshot, zone stays, staff workflow). Pure and deterministic.
 *
 * Rules: nothing is invented or combined across recordings; a missing measurement stays null (shown
 * as unavailable, never as zero); counter visits are not purchases; entries are door crossings, not
 * unique customers; unvalidated table inference never produces a headline figure or an insight.
 */
import type { Bucket, TableSnapshot } from '@/data/api/analytics'
import { clockLabel, durationLabel, tableName } from './format'

export interface TrendPoint {
  startMs: number
  endMs: number
  label: string
  values: number[]
}

export interface Trend {
  /** Series names, in the order of TrendPoint.values. */
  series: string[]
  points: TrendPoint[]
  bucketMs: number
  /** Index of the busiest bucket (largest total), null when every bucket is empty. */
  busiest: number | null
  /** Other buckets with the same total as the busiest one. */
  ties: number
}

export const intervalLabel = (startMs: number, endMs: number): string => `${clockLabel(startMs)}–${clockLabel(endMs)}`

function trendOf(buckets: readonly Bucket[], bucketMs: number, series: string[], pick: (b: Bucket) => number[], untilMs: number | null, atEnd = false): Trend {
  const points = buckets
    .filter((b) => untilMs === null || b.start_ms < untilMs)
    .map((b) => ({ startMs: b.start_ms, endMs: b.end_ms, label: clockLabel(atEnd ? b.end_ms : b.start_ms), values: pick(b) }))
  const totals = points.map((p) => p.values.reduce((a, v) => a + v, 0))
  const max = Math.max(0, ...totals)
  const busiest = max > 0 ? totals.indexOf(max) : null
  return { series, points, bucketMs, busiest, ties: busiest === null ? 0 : totals.filter((t) => t === max).length - 1 }
}

/** Entries and counter visits per bucket (the API's timeseries). */
export function customerTrend(buckets: readonly Bucket[], bucketMs: number, untilMs: number | null = null): Trend {
  return trendOf(buckets, bucketMs, ['Entries', 'Counter visits'], (b) => [b.entries, b.cashier_visits], untilMs)
}

/** Occupied tables at the end of each bucket, labelled by that instant (the busiest bucket is the most occupied one). */
export function tableTrend(buckets: readonly Bucket[], bucketMs: number, untilMs: number | null = null): Trend {
  return trendOf(buckets, bucketMs, ['Occupied tables'], (b) => [b.occupied_tables], untilMs, true)
}

export interface Measured {
  count: number
  meanMs: number | null
}

/** Mean of every completed occupancy episode across the run's tables (per-table means weighted by their counts). */
export function averageTableStay(tables: readonly TableSnapshot[]): Measured {
  let count = 0
  let total = 0
  for (const t of tables) {
    const e = t.utilization.completed_occupancy_episodes
    if (!e || e.count === 0 || e.mean_ms === null) continue
    count += e.count
    total += e.mean_ms * e.count
  }
  return { count, meanMs: count ? total / count : null }
}

export interface Occupancy {
  /** Occupied share of all reliably observed table time, 0–100; null when nothing was observed. */
  pct: number | null
  perTable: { tableId: string; pct: number | null }[]
}

export function occupancy(tables: readonly TableSnapshot[]): Occupancy {
  const observed = tables.reduce((a, t) => a + t.utilization.reliable_observed_ms, 0)
  const occupied = tables.reduce((a, t) => a + t.utilization.occupied_ms, 0)
  return {
    pct: observed > 0 ? (100 * occupied) / observed : null,
    perTable: tables.map((t) => ({ tableId: t.table_id, pct: t.utilization.occupancy_pct })),
  }
}

export interface OpenRequest {
  tableId: string
  /** waiting: nobody has taken it yet; in_progress: an employee took it. */
  state: 'waiting' | 'in_progress'
  openedAtMs: number
}

export interface InsightInput {
  atMs: number
  /** Full-recording summary (the Manager's default) rather than a replay instant. */
  summary: boolean
  customer: Trend | null
  tables: Trend | null
  areas: { label: string; dwellMs: number }[] | null
  /** Validated per-table occupancy only (null for unvalidated or table-less runs). */
  occupancy: { tableId: string; pct: number | null }[] | null
  requests: {
    /** Requests raised so far (repeat alerts excluded); null when unknown. */
    raised: number | null
    /** Completed by staff; null when staff completions are not measured here. */
    completed: number | null
    open: OpenRequest[]
  } | null
}

export interface Insight {
  id: string
  tone: 'attention' | 'good' | 'info'
  text: string
}

const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`

function trendCounts(t: Trend, i: number): string {
  const p = t.points[i]!
  if (t.series.length === 1) return plural(p.values[0]!, 'table') + ' occupied'
  return t.series
    .map((name, k) => [name, p.values[k]!] as const)
    .filter(([, v]) => v > 0)
    .map(([name, v]) => (name === 'Entries' ? plural(v, 'entry', 'entries') : plural(v, 'counter visit')))
    .join(' and ')
}

/** Up to four short statements, each backed by a figure on screen. Attention first. */
export function overviewInsights(input: InsightInput): Insight[] {
  const out: Insight[] = []
  const at = clockLabel(input.atMs)
  const r = input.requests
  if (r) {
    const waiting = r.open.filter((o) => o.state === 'waiting').sort((a, b) => a.openedAtMs - b.openedAtMs)
    for (const w of waiting.slice(0, 2)) {
      const since = durationLabel(Math.max(0, input.atMs - w.openedAtMs))
      out.push({
        id: `waiting-${w.tableId}`,
        tone: 'attention',
        text: input.summary
          ? `${tableName(w.tableId)} was still waiting for cleaning at the end of the recording, ${since} after the alert.`
          : `${tableName(w.tableId)} has been waiting for cleaning for ${since}.`,
      })
    }
    const inProgress = r.open.filter((o) => o.state === 'in_progress')
    if (inProgress.length) {
      out.push({
        id: 'in-progress',
        tone: 'info',
        text:
          inProgress.length === 1
            ? `${tableName(inProgress[0]!.tableId)} is being cleaned (taken by staff, not yet marked cleaned).`
            : `${inProgress.length} tables are being cleaned (taken by staff, not yet marked cleaned).`,
      })
    }
    if (r.open.length === 0 && r.raised !== null) {
      if (r.raised === 0) out.push({ id: 'no-requests', tone: 'info', text: `No cleaning request was raised by ${at}.` })
      else if (r.completed !== null && r.completed === r.raised)
        out.push({ id: 'all-completed', tone: 'good', text: r.raised === 1 ? 'The cleaning request was completed.' : `All ${r.raised} cleaning requests were completed.` })
      else out.push({ id: 'none-outstanding', tone: 'good', text: `No cleaning request is outstanding at ${at}.` })
    }
  }
  const c = input.customer
  if (c && c.busiest !== null) {
    const p = c.points[c.busiest]!
    out.push({
      id: 'busiest-period',
      tone: 'info',
      text: `The busiest recorded period was ${intervalLabel(p.startMs, p.endMs)}, with ${trendCounts(c, c.busiest)}${
        c.ties ? ` (${plural(c.ties, 'other period')} matched it)` : ''
      }.`,
    })
    const k = c.series.indexOf('Counter visits')
    const withCounter = k < 0 ? 0 : c.points.filter((pt) => pt.values[k]! > 0).length
    if (withCounter > 0 && c.points.length >= 3) {
      out.push({ id: 'counter-spread', tone: 'info', text: `Counter visits were recorded in ${withCounter} of ${c.points.length} intervals.` })
    }
  }
  const areas = input.areas?.filter((a) => a.dwellMs > 0) ?? []
  if (areas.length) {
    const top = [...areas].sort((a, b) => b.dwellMs - a.dwellMs || a.label.localeCompare(b.label))[0]!
    out.push({ id: 'top-area', tone: 'info', text: `${top.label} recorded the most time spent (${durationLabel(top.dwellMs)} observed).` })
  }
  const t = input.tables
  if (t && t.busiest !== null) {
    const p = t.points[t.busiest]!
    // Occupied tables are counted at the end of each bucket.
    out.push({
      id: 'busiest-tables',
      tone: 'info',
      text: `Table occupancy peaked at ${clockLabel(p.endMs)}, with ${trendCounts(t, t.busiest)}${t.ties ? ` (${plural(t.ties, 'other interval')} matched it)` : ''}.`,
    })
  }
  const occ = input.occupancy?.filter((o): o is { tableId: string; pct: number } => o.pct !== null && o.pct > 0) ?? []
  if (occ.length) {
    const top = [...occ].sort((a, b) => b.pct - a.pct || a.tableId.localeCompare(b.tableId))[0]!
    out.push({ id: 'top-table', tone: 'info', text: `${tableName(top.tableId)} was occupied for the largest share of observed time (${Math.round(top.pct)}%).` })
  }
  return out.slice(0, 4)
}
