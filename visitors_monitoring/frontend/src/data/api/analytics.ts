/**
 * Read-only client for the Stage 5B.1 analytics routes (docs/analytics.md):
 *   GET /api/v1/runs/{run_id}/analytics/{overview|tables|incidents|visitors|timeseries}
 * Shared query: as_of_ms (playhead), camera_id. incidents: repeatable status.
 * timeseries: bucket_ms in ALLOWED_BUCKETS. Responses are checked structurally
 * for the fields the UI reads; unknown extra fields are tolerated.
 */
import { ApiError, DEFAULT_API_BASE, type ApiOptions, type FetchLike } from './client'

export const ALLOWED_BUCKETS = [5000, 10000, 30000, 60000, 300000, 900000] as const
export type BucketMs = (typeof ALLOWED_BUCKETS)[number]

export interface Timeline {
  requested_as_of_ms: number | null
  as_of_ms: number
  as_of_source: 'requested' | 'run_duration' | 'latest_event' | 'none'
  as_of_clamped: boolean
  timeline_start_ms: number
  timeline_end_ms: number | null
  timeline_end_source: 'run_duration' | 'latest_event' | 'none'
  limitations: string[]
}

export interface Stats {
  count: number
  mean_ms: number | null
  median_ms: number | null
  min_ms: number | null
  max_ms: number | null
}

export interface TableCounts {
  monitored_tables: number
  occupied: number
  clear: number
  available: number
  dirty: number
  unknown: number
  never_observed: number
  requiring_attention: number
  excluded_tables: number
}

export interface CleaningPerformance {
  incidents_total: number
  active_incidents: number
  open_incidents: number
  /** Ended by review_needed (guests sat down before clearing). */
  review_incidents: number
  /** Camera-verified clearances only. */
  resolved_incidents: number
  /** Stage 8B: ended because dirty monitoring was switched off (absent on older APIs). */
  dismissed_incidents?: number
  unconfirmed_incidents?: number
  /** Alert to camera confirmation, camera-verified incidents only. Not hands-on cleaning time. */
  alert_to_resolution: Stats
  oldest_active_incident: { incident_id: string; table_id: string; elapsed_since_open_ms: number } | null
  total_observed_dirty_ms: number
  dirty_to_clear: Stats
}

export interface CameraVisitorMetrics {
  camera_id: string
  entries: number
  exits: number
  entries_minus_exits: number
  cashier_visit_events: number
  tracks_with_cashier_visit: number
  track_lost_events: number
  gates: { zone_id: string; entries: number; exits: number }[]
  first_event_ms: number | null
  latest_event_ms: number | null
}

export interface UnavailableMetric {
  metric: string
  value: null
  reason: string
}

export interface AnalyticsDiagnostic {
  code: string
  camera_id: string | null
  table_id: string | null
  incident_id: string | null
  event_ids: string[]
  detail: string
}

export interface Overview {
  run_id: string
  camera_id: string | null
  available_cameras: string[]
  timeline: Timeline
  tables: TableCounts
  cleaning: CleaningPerformance
  visitors: CameraVisitorMetrics[]
  unavailable_metrics: UnavailableMetric[]
  attention: { kind: string; table_id: string | null; since_ms: number; elapsed_ms: number; message: string }[]
  diagnostics: AnalyticsDiagnostic[]
}

export type TableStateName = 'occupied' | 'clear' | 'dirty' | 'unknown'

export interface TableSnapshot {
  camera_id: string
  table_id: string
  zone: string | null
  seat_count: number | null
  observed: boolean
  current_state: TableStateName
  state_since_ms: number | null
  available: boolean
  requires_attention: boolean
  active_incident_id: string | null
  /** Stage 8B (absent on older APIs): occupancy-only tables and runtime switch-offs. */
  dirty_monitoring?: 'enabled' | 'disabled_in_config' | 'disabled'
  dirty_monitoring_disabled_at_ms?: number | null
  /** Stage 8B: tabletop polygon, normalised image coordinates of the camera. */
  table_outline?: [number, number][] | null
  seat_zones?: { seat_id: string; polygon: [number, number][] }[] | null
  utilization: {
    window_ms: number
    unobserved_ms: number
    occupied_ms: number
    unknown_ms: number
    reliable_observed_ms: number
    occupancy_pct: number | null
    observation_coverage_pct: number | null
    /** Guests' stays that ended by the as-of instant (absent on older APIs). */
    completed_occupancy_episodes?: Stats
  }
}

export interface TablesAnalytics {
  run_id: string
  timeline: Timeline
  counts: TableCounts
  tables: TableSnapshot[]
  diagnostics: AnalyticsDiagnostic[]
}

export type IncidentApiStatus = 'open' | 'review' | 'resolved' | 'dismissed' | 'unconfirmed'

export interface IncidentSnapshot {
  incident_id: string
  camera_id: string
  table_id: string
  /** resolved = camera-verified clearance · review = reoccupied before clearing (ended) · dismissed = monitoring switched off (ended). */
  status: IncidentApiStatus
  active: boolean
  /** Stage 8B fields are optional so an older API still works. */
  camera_verified?: boolean
  opened_at_ms: number | null
  resolved_at_ms: number | null
  dismissed_at_ms?: number | null
  ended_at_ms?: number | null
  departure_at_ms?: number | null
  dirty_since_ms?: number | null
  departure_to_dirty_ms?: number | null
  dirty_to_open_ms?: number | null
  camera_clear_since_ms?: number | null
  unobserved_ms?: number | null
  arrival_at_ms?: number | null
  occupancy_duration_ms?: number | null
  dirty_duration_ms?: number | null
  turnaround_ms?: number | null
  elapsed_since_open_ms: number | null
  alert_to_resolution_ms: number | null
  dirty_to_resolution_ms: number | null
  producer_open_duration_ms: number | null
  producer_resolution_duration_ms: number | null
  diagnostic_codes: string[]
}

export interface IncidentsAnalytics {
  run_id: string
  timeline: Timeline
  performance: CleaningPerformance
  incidents: IncidentSnapshot[]
  diagnostics: AnalyticsDiagnostic[]
}

export interface VisitorsAnalytics {
  run_id: string
  timeline: Timeline
  cameras: CameraVisitorMetrics[]
  unavailable_metrics: UnavailableMetric[]
  notes: string[]
}

export interface Bucket {
  start_ms: number
  end_ms: number
  end_inclusive: boolean
  entries: number
  exits: number
  cashier_visits: number
  track_lost: number
  occupied_tables: number
  available_tables: number
  dirty_tables: number
  unknown_tables: number
  active_incidents: number
}

export interface TimeseriesAnalytics {
  run_id: string
  camera_id: string | null
  timeline: Timeline
  bucket_ms: number
  bucket_count: number
  buckets: Bucket[]
}

function isObject(v: unknown): v is Record<string, unknown> {
  return typeof v === 'object' && v !== null && !Array.isArray(v)
}

function need(obj: unknown, keys: string[], where: string): asserts obj is Record<string, unknown> {
  if (!isObject(obj)) throw new ApiError('payload', `${where}: expected an object.`)
  for (const k of keys) if (!(k in obj)) throw new ApiError('payload', `${where}: missing field '${k}'.`)
}

function checkTimeline(t: unknown, where: string): void {
  need(t, ['as_of_ms', 'as_of_source', 'timeline_end_ms', 'timeline_end_source', 'limitations'], `${where}.timeline`)
  if (typeof t.as_of_ms !== 'number' || !Number.isInteger(t.as_of_ms)) throw new ApiError('payload', `${where}.timeline: as_of_ms must be an integer.`)
}

export interface Scope {
  runId: string
  cameraId: string
  asOfMs: number
}

function query(scope: Scope, extra: [string, string][] = []): string {
  const params = new URLSearchParams([
    ['as_of_ms', String(Math.max(0, Math.round(scope.asOfMs)))],
    ['camera_id', scope.cameraId],
    ...extra,
  ])
  return params.toString()
}

async function getJson(path: string, opts: ApiOptions): Promise<unknown> {
  const url = `${(opts.baseUrl ?? DEFAULT_API_BASE).replace(/\/$/, '')}${path}`
  const doFetch: FetchLike = opts.fetchImpl ?? ((input, init) => fetch(input, init))
  let response: Response
  try {
    response = await doFetch(url, { signal: opts.signal, headers: { Accept: 'application/json' } })
  } catch (error) {
    if (opts.signal?.aborted || (error instanceof DOMException && error.name === 'AbortError')) {
      throw new ApiError('aborted', 'Request was cancelled.')
    }
    throw new ApiError('network', 'The backend API is not reachable.')
  }
  const text = await response.text()
  let body: unknown = null
  try {
    body = text ? JSON.parse(text) : null
  } catch {
    throw new ApiError('payload', `Analytics returned a response that is not JSON (HTTP ${response.status}).`, response.status)
  }
  if (!response.ok) {
    const err = isObject(body) && isObject(body.error) ? body.error : null
    const code = err && typeof err.code === 'string' ? err.code : null
    const message = err && typeof err.message === 'string' ? err.message : `HTTP ${response.status}`
    throw new ApiError('http', `Analytics request failed: ${message}`, response.status, code)
  }
  return body
}

const base = (runId: string) => `/api/v1/runs/${encodeURIComponent(runId)}/analytics`

export async function fetchOverview(scope: Scope, opts: ApiOptions = {}): Promise<Overview> {
  const body = await getJson(`${base(scope.runId)}/overview?${query(scope)}`, opts)
  need(body, ['run_id', 'timeline', 'tables', 'cleaning', 'visitors', 'unavailable_metrics', 'attention', 'diagnostics'], 'overview')
  checkTimeline(body.timeline, 'overview')
  need(body.tables, ['monitored_tables', 'occupied', 'available', 'dirty', 'unknown'], 'overview.tables')
  need(body.cleaning, ['active_incidents', 'resolved_incidents', 'alert_to_resolution'], 'overview.cleaning')
  if (!Array.isArray(body.visitors)) throw new ApiError('payload', 'overview.visitors must be an array.')
  return body as unknown as Overview
}

export async function fetchTables(scope: Scope, opts: ApiOptions = {}): Promise<TablesAnalytics> {
  const body = await getJson(`${base(scope.runId)}/tables?${query(scope)}`, opts)
  need(body, ['run_id', 'timeline', 'counts', 'tables', 'diagnostics'], 'tables')
  checkTimeline(body.timeline, 'tables')
  if (!Array.isArray(body.tables)) throw new ApiError('payload', 'tables.tables must be an array.')
  body.tables.forEach((t, i) => need(t, ['table_id', 'camera_id', 'current_state', 'utilization'], `tables.tables[${i}]`))
  return body as unknown as TablesAnalytics
}

export async function fetchIncidents(
  scope: Scope,
  statuses: IncidentApiStatus[] = [],
  opts: ApiOptions = {},
): Promise<IncidentsAnalytics> {
  const body = await getJson(`${base(scope.runId)}/incidents?${query(scope, statuses.map((s) => ['status', s]))}`, opts)
  need(body, ['run_id', 'timeline', 'performance', 'incidents', 'diagnostics'], 'incidents')
  checkTimeline(body.timeline, 'incidents')
  if (!Array.isArray(body.incidents)) throw new ApiError('payload', 'incidents.incidents must be an array.')
  body.incidents.forEach((t, i) => need(t, ['incident_id', 'table_id', 'status', 'elapsed_since_open_ms'], `incidents.incidents[${i}]`))
  return body as unknown as IncidentsAnalytics
}

export async function fetchVisitors(scope: Scope, opts: ApiOptions = {}): Promise<VisitorsAnalytics> {
  const body = await getJson(`${base(scope.runId)}/visitors?${query(scope)}`, opts)
  need(body, ['run_id', 'timeline', 'cameras', 'unavailable_metrics', 'notes'], 'visitors')
  checkTimeline(body.timeline, 'visitors')
  return body as unknown as VisitorsAnalytics
}

export async function fetchTimeseries(scope: Scope, bucketMs: BucketMs, opts: ApiOptions = {}): Promise<TimeseriesAnalytics> {
  const body = await getJson(`${base(scope.runId)}/timeseries?${query(scope, [['bucket_ms', String(bucketMs)]])}`, opts)
  need(body, ['run_id', 'timeline', 'bucket_ms', 'buckets'], 'timeseries')
  checkTimeline(body.timeline, 'timeseries')
  if (!Array.isArray(body.buckets)) throw new ApiError('payload', 'timeseries.buckets must be an array.')
  return body as unknown as TimeseriesAnalytics
}

/** One verified backend aggregate for a single run, camera and playhead. */
export interface AnalyticsSnapshot {
  key: string
  asOfMs: number
  receivedAt: number
  latencyMs: number
  overview: Overview
  tables: TablesAnalytics
  incidents: IncidentsAnalytics
  visitors: VisitorsAnalytics
  timeseries: TimeseriesAnalytics
}

/** Smallest allowed bucket giving at most `maxBars` buckets over the run (10 s for demo1, 30 s for G421). */
export function chooseBucket(durationMs: number, maxBars = 12): BucketMs {
  return ALLOWED_BUCKETS.find((b) => Math.ceil(Math.max(1, durationMs) / b) <= maxBars) ?? 900000
}

export async function fetchSnapshot(scope: Scope & { bucketMs?: BucketMs }, opts: ApiOptions = {}): Promise<AnalyticsSnapshot> {
  const started = performance.now()
  const [overview, tables, incidents, visitors, timeseries] = await Promise.all([
    fetchOverview(scope, opts),
    fetchTables(scope, opts),
    fetchIncidents(scope, [], opts),
    fetchVisitors(scope, opts),
    fetchTimeseries(scope, scope.bucketMs ?? 10000, opts),
  ])
  for (const part of [overview, tables, incidents, visitors, timeseries]) {
    if (part.run_id !== scope.runId) throw new ApiError('payload', `Analytics answered for run ${part.run_id}, not ${scope.runId}.`)
  }
  return {
    key: snapshotKey(scope.runId, scope.cameraId),
    asOfMs: overview.timeline.as_of_ms,
    receivedAt: Date.now(),
    latencyMs: Math.round(performance.now() - started),
    overview,
    tables,
    incidents,
    visitors,
    timeseries,
  }
}

export function snapshotKey(runId: string, cameraId: string): string {
  return `${runId}\u0000${cameraId}`
}

/**
 * The API lists a camera only once it has an event by as_of_ms. When the run has visitor
 * events for that camera later on, an earlier instant is a valid empty interval: zeros.
 */
export function cameraAt(snap: AnalyticsSnapshot, cameraId: string, runHasVisitorEvents: boolean): CameraVisitorMetrics | undefined {
  const cam = snap.visitors.cameras.find((c) => c.camera_id === cameraId)
  if (cam || !runHasVisitorEvents) return cam
  return {
    camera_id: cameraId,
    entries: 0,
    exits: 0,
    entries_minus_exits: 0,
    cashier_visit_events: 0,
    tracks_with_cashier_visit: 0,
    track_lost_events: 0,
    gates: [],
    first_event_ms: null,
    latest_event_ms: null,
  }
}

/** Stage 5B.2 movement heatmap (person-seconds per normalised image cell). */
export interface Heatmap {
  run_id: string
  camera_id: string
  coverage: { processed_start_ms: number; processed_end_ms: number; observed_until_ms: number; config_status: string; config?: string }
  grid: { width: number; height: number; origin: string }
  window_from_ms: number
  included_until_ms: number
  unit: 'person_seconds'
  cells: number[][]
  total_person_seconds: number
  max_cell_person_seconds: number
  bins_included: number
  /** Stage 7: person-seconds per producer zone tag (absent on an older API). */
  zone_located_person_seconds?: Record<string, number> | null
  mass_check: { cells_sum_ms: number; eligible_weight_ms: number; equal: boolean }
  filters: string[]
  unavailable_metrics: UnavailableMetric[]
}

export async function fetchHeatmap(scope: Scope & { gridW?: number; gridH?: number }, opts: ApiOptions = {}): Promise<Heatmap> {
  const extra: [string, string][] = [
    ['from_ms', '0'],
    ['grid_w', String(scope.gridW ?? 32)],
    ['grid_h', String(scope.gridH ?? 18)],
  ]
  const body = await getJson(`${base(scope.runId)}/heatmap?${query(scope, extra)}`, opts)
  need(body, ['cells', 'grid', 'total_person_seconds', 'mass_check', 'included_until_ms', 'unit'], 'heatmap')
  const cells = body.cells
  if (!Array.isArray(cells) || cells.some((r) => !Array.isArray(r) || r.some((v) => typeof v !== 'number'))) {
    throw new ApiError('payload', 'heatmap.cells must be a grid of numbers.')
  }
  return body as unknown as Heatmap
}

/** Stage 5B.2 zone stays (qualified visits) at an instant; only the fields RYM shows. */
export interface ZoneMetrics {
  zone_id: string
  kind: string
  qualified_stays: number
  active_stays: number
  tracker_identities: number
  dwell_ms_total: number
  completed_stays: Stats
}

export interface Journeys {
  run_id: string
  camera_id: string
  timeline: Timeline
  counter_interactions: number
  counter_tracker_identities: number
  zones: ZoneMetrics[]
}

export async function fetchJourneys(scope: Scope, opts: ApiOptions = {}): Promise<Journeys> {
  const body = await getJson(`${base(scope.runId)}/journeys?${query(scope, [])}`, opts)
  need(body, ['zones', 'counter_interactions', 'timeline'], 'journeys')
  if (!Array.isArray(body.zones)) throw new ApiError('payload', 'journeys.zones must be a list.')
  return body as unknown as Journeys
}
