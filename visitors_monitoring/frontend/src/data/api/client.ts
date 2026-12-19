/**
 * Read-only adapter for the local backend API (docs/backend.md).
 *   GET /api/v1/runs                     -> {items, next_cursor: string|null}
 *   GET /api/v1/runs/{run_id}/events     -> {items, next_cursor?}  (omitted on last page)
 * Every page is validated; all pages are consumed; ordering is preserved and
 * duplicates are dropped by (run_id, event_id). Nothing here falls back to sample data.
 */
import type { OperationalEvent } from '@/domain/events'
import { EventValidationError, parseEvent } from '@/domain/parse'
import { compareEvents } from '@/domain/timeline'

export type ApiErrorKind = 'network' | 'http' | 'payload' | 'aborted'

export class ApiError extends Error {
  readonly kind: ApiErrorKind
  readonly status: number | null
  readonly code: string | null
  constructor(kind: ApiErrorKind, message: string, status: number | null = null, code: string | null = null) {
    super(message)
    this.name = 'ApiError'
    this.kind = kind
    this.status = status
    this.code = code
  }
}

export type RunMode = 'recorded' | 'live'
export type RunStatus = 'created' | 'running' | 'completed' | 'failed' | 'cancelled'

export interface ApiRun {
  run_id: string
  mode: RunMode
  status: RunStatus
  started_at_utc: string | null
  duration_ms: number | null
  metadata: Record<string, unknown>
  created_at: string
  updated_at: string
}

export type FetchLike = (input: string, init?: RequestInit) => Promise<Response>

export interface ApiOptions {
  baseUrl?: string
  signal?: AbortSignal
  fetchImpl?: FetchLike
}

export const DEFAULT_API_BASE: string = (import.meta.env?.VITE_API_BASE as string | undefined) ?? ''
const MAX_PAGES = 1000

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

async function getJson(path: string, opts: ApiOptions): Promise<unknown> {
  const url = `${(opts.baseUrl ?? DEFAULT_API_BASE).replace(/\/$/, '')}${path}`
  const doFetch = opts.fetchImpl ?? ((input: string, init?: RequestInit) => fetch(input, init))
  let response: Response
  try {
    response = await doFetch(url, { signal: opts.signal, headers: { Accept: 'application/json' } })
  } catch (error) {
    if (opts.signal?.aborted || (error instanceof DOMException && error.name === 'AbortError')) {
      throw new ApiError('aborted', 'Request was cancelled.')
    }
    throw new ApiError('network', 'The backend API is not reachable. Start it on port 8000 or set VITE_API_PROXY_TARGET.')
  }
  let body: unknown = null
  const text = await response.text()
  if (text) {
    try {
      body = JSON.parse(text)
    } catch {
      throw new ApiError('payload', `The API returned a response that is not JSON (HTTP ${response.status}).`, response.status)
    }
  }
  if (!response.ok) {
    const error = isObject(body) && isObject(body.error) ? body.error : null
    const code = error && typeof error.code === 'string' ? error.code : null
    const message = error && typeof error.message === 'string' ? error.message : `HTTP ${response.status}`
    throw new ApiError('http', `The API rejected the request: ${message}`, response.status, code)
  }
  return body
}

function nextCursor(page: Record<string, unknown>, where: string): string | null {
  if (!('next_cursor' in page) || page.next_cursor === null) return null
  if (typeof page.next_cursor !== 'string' || page.next_cursor === '') {
    throw new ApiError('payload', `${where}: next_cursor must be a non-empty string, null or omitted.`)
  }
  return page.next_cursor
}

const RUN_MODES: RunMode[] = ['recorded', 'live']
const RUN_STATUSES: RunStatus[] = ['created', 'running', 'completed', 'failed', 'cancelled']

export function parseRun(raw: unknown, where: string): ApiRun {
  if (!isObject(raw)) throw new ApiError('payload', `${where}: run must be an object.`)
  const { run_id, mode, status, started_at_utc, duration_ms, created_at, updated_at, metadata } = raw
  if (typeof run_id !== 'string' || run_id === '') throw new ApiError('payload', `${where}: run_id is missing.`)
  if (!RUN_MODES.includes(mode as RunMode)) throw new ApiError('payload', `${where}: mode is not recorded or live.`)
  if (!RUN_STATUSES.includes(status as RunStatus)) throw new ApiError('payload', `${where}: status is not a known run status.`)
  if (started_at_utc !== null && typeof started_at_utc !== 'string') throw new ApiError('payload', `${where}: started_at_utc must be a string or null.`)
  if (duration_ms !== null && (typeof duration_ms !== 'number' || !Number.isSafeInteger(duration_ms) || duration_ms < 0)) {
    throw new ApiError('payload', `${where}: duration_ms must be a non-negative integer or null.`)
  }
  if (typeof created_at !== 'string' || typeof updated_at !== 'string') {
    throw new ApiError('payload', `${where}: created_at and updated_at must be strings.`)
  }
  return {
    run_id,
    mode: mode as RunMode,
    status: status as RunStatus,
    started_at_utc: (started_at_utc as string | null) ?? null,
    duration_ms: (duration_ms as number | null) ?? null,
    metadata: isObject(metadata) ? metadata : {},
    created_at,
    updated_at,
  }
}

async function collectPages<T>(
  firstPath: (cursor: string | null) => string,
  parseItems: (items: unknown[], where: string) => T[],
  label: string,
  opts: ApiOptions,
): Promise<{ items: T[]; pages: number }> {
  const items: T[] = []
  const seenCursors = new Set<string>()
  let cursor: string | null = null
  let pages = 0
  do {
    if (pages >= MAX_PAGES) throw new ApiError('payload', `${label}: more than ${MAX_PAGES} pages; stopping.`)
    const body = await getJson(firstPath(cursor), opts)
    pages += 1
    const where = `${label} page ${pages}`
    if (!isObject(body) || !Array.isArray(body.items)) {
      throw new ApiError('payload', `${where}: expected an object with an items array.`)
    }
    items.push(...parseItems(body.items, where))
    cursor = nextCursor(body, where)
    if (cursor !== null) {
      if (seenCursors.has(cursor)) throw new ApiError('payload', `${where}: the API repeated a cursor.`)
      seenCursors.add(cursor)
    }
  } while (cursor !== null)
  return { items, pages }
}

export async function fetchRuns(opts: ApiOptions = {}): Promise<ApiRun[]> {
  const { items } = await collectPages(
    (cursor) => `/api/v1/runs?limit=200${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ''}`,
    (raw, where) => raw.map((r, i) => parseRun(r, `${where} item ${i + 1}`)),
    'Runs',
    opts,
  )
  return items
}

export interface EventsResult {
  events: OperationalEvent[]
  pages: number
  duplicatesDropped: number
}

export async function fetchRunEvents(runId: string, opts: ApiOptions = {}): Promise<EventsResult> {
  const path = (cursor: string | null) =>
    `/api/v1/runs/${encodeURIComponent(runId)}/events?limit=1000${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ''}`
  const { items, pages } = await collectPages(
    path,
    (raw, where) =>
      raw.map((item, i) => {
        try {
          const event = parseEvent(item, `${where} item ${i + 1}`)
          if (event.run_id !== runId) {
            throw new ApiError('payload', `${where} item ${i + 1}: event belongs to run ${event.run_id}, not ${runId}.`)
          }
          return event
        } catch (error) {
          if (error instanceof EventValidationError) throw new ApiError('payload', error.message)
          throw error
        }
      }),
    `Events for ${runId}`,
    opts,
  )
  const seen = new Set<string>()
  const events: OperationalEvent[] = []
  let duplicatesDropped = 0
  let previous: OperationalEvent | null = null
  for (const event of items) {
    if (seen.has(event.event_id)) {
      duplicatesDropped += 1
      continue
    }
    if (previous && compareEvents(previous, event) > 0) {
      throw new ApiError('payload', `Events for ${runId}: page order is not (ts_ms, event_id) at ${event.event_id}.`)
    }
    seen.add(event.event_id)
    events.push(event)
    previous = event
  }
  return { events, pages, duplicatesDropped }
}
