/**
 * Business summary of the café zones (Stage 7): recorded visits and observed time per area.
 *
 * - Visits are the API's qualified zone stays (a stay counts once it lasted 3 s at the counter,
 *   2 s elsewhere). They include repeat visits; tracker identities are not customers.
 * - Observed time is the stay dwell. "Located" time is the part with a reliable floor position
 *   (what the time-spent heat can draw). Where it is clearly lower, the camera does not see
 *   people's feet there (e.g. cut off at the frame edge): coverage is partial, and the heat
 *   under-shows that area. Nothing is boosted or relocated to compensate.
 */
import type { Heatmap, Journeys } from '@/data/api/analytics'

export const TRAFFIC_ZONES = ['counter', 'tables', 'lounge', 'coffee'] as const
export type TrafficZone = (typeof TRAFFIC_ZONES)[number]

export const ZONE_LABEL: Record<string, string> = {
  counter: 'Service counter',
  tables: 'Seating',
  lounge: 'Lounge',
  coffee: 'Coffee station',
}

/** Below this share of located time an area is labelled "partial coverage". */
export const PARTIAL_COVERAGE = 0.9

/** Zones that are diagnostics only (never business areas on the map or in totals). */
export const DIAGNOSTIC_ZONES: ReadonlySet<string> = new Set(['queue'])

export interface ZoneRow {
  zoneId: string
  label: string
  visits: number
  /** visits / all visits of the drawn zones */
  share: number
  trackerIds: number
  dwellMs: number
  medianStayMs: number | null
  /** Located (heat-drawable) time; null when the API does not report it. */
  locatedMs: number | null
  /** locatedMs / dwellMs, capped at 1; null when unknown or no dwell. */
  locatedShare: number | null
  coverage: 'full' | 'partial' | 'unknown'
}

/**
 * Rows for the drawn areas: the café's four zones when a layout is drawn, otherwise every
 * non-diagnostic zone the API reports for this camera.
 *
 * `counterVisits`: the counter visit events (`cashier_visited`) at the same instant. The producer
 * dates each one at the START of its counter stay, while a zone stay is counted only once it
 * qualifies (start + 3 s at the counter). Using the events keeps the map equal to the "Counter
 * visits" card at every playhead (02:50 → 7 on run D, where the 7th stay qualifies at 02:51).
 * Totals agree once every stay has qualified (11 for the whole recording).
 */
export function zoneRows(journeys: Journeys, heatmap: Heatmap | null, withLayout = true, counterVisits: number | null = null): ZoneRow[] {
  const located = heatmap?.zone_located_person_seconds ?? null
  const ids: readonly string[] = withLayout ? TRAFFIC_ZONES : journeys.zones.map((z) => z.zone_id).filter((id) => !DIAGNOSTIC_ZONES.has(id))
  const rows = ids.map((id) => {
    const z = journeys.zones.find((x) => x.zone_id === id)
    const dwellMs = z?.dwell_ms_total ?? 0
    const locMs = located ? Math.round((located[id] ?? 0) * 1000) : null
    const locatedShare = locMs === null || dwellMs <= 0 ? null : Math.min(1, locMs / dwellMs)
    return {
      zoneId: id,
      label: ZONE_LABEL[id] ?? id.charAt(0).toUpperCase() + id.slice(1).replace(/_/g, ' '),
      visits: id === 'counter' && counterVisits !== null ? counterVisits : (z?.qualified_stays ?? 0),
      share: 0,
      trackerIds: z?.tracker_identities ?? 0,
      dwellMs,
      medianStayMs: z?.completed_stays.median_ms ?? null,
      locatedMs: locMs,
      locatedShare,
      coverage: locatedShare === null ? 'unknown' : locatedShare < PARTIAL_COVERAGE ? 'partial' : 'full',
    } satisfies ZoneRow
  })
  const total = rows.reduce((a, r) => a + r.visits, 0)
  return rows.map((r) => ({ ...r, share: total > 0 ? r.visits / total : 0 }))
}

/** One plain sentence for the manager; never mentions people or customers as counted units. */
export function trafficHeadline(rows: readonly ZoneRow[]): string {
  const total = rows.reduce((a, r) => a + r.visits, 0)
  if (total === 0) return 'No area visits recorded yet.'
  const top = [...rows].sort((a, b) => b.visits - a.visits)[0]!
  const counter = rows.find((r) => r.zoneId === 'counter')
  return `${top.label} had the most recorded visits (${Math.round(top.share * 100)}%).${
    counter && counter.zoneId !== top.zoneId ? ` The service counter had ${counter.visits}.` : ''
  }`
}
