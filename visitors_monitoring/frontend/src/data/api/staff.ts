/**
 * Shared staff actions (Stage 5B.2, docs/analytics_5b_2.md). Only active when the API
 * registers the routes (DELEVER_VISITORS_ENABLE_STAGE_5B2=true). Actor IDs are
 * unverified demo labels. A write is shown as done only after a 201/200 response.
 */
import { ApiError, DEFAULT_API_BASE, type ApiOptions, type FetchLike } from './client'

export type StaffActionType = 'acknowledge' | 'still_in_use' | 'staff_completed'
export type StaffStatus =
  | 'not_open'
  | 'open_unassigned'
  | 'assigned'
  | 'review_requested'
  | 'staff_completed'
  | 'verification_review'
  | 'resolved'
  | 'reoccupied'
  | 'dismissed'
  | 'unconfirmed'
  /** Stage 8B.1 MVP: marked cleaned by the employee; the task is closed. */
  | 'completed'
  /** Stage 8B.1: an alert for a visit already marked cleaned; not a task. */
  | 'repeat_alert'
export type VerificationStatus =
  | 'not_completed'
  | 'pending'
  | 'verified'
  | 'review_required'
  | 'unavailable'
  | 'camera_only'
  | 'monitoring_disabled'
  | 'reoccupied'
  | 'not_confirmed'
  | 'not_required'

export interface ReplaySession {
  session_id: string
  run_id: string
  label: string | null
  created_at: string
}

export interface SessionResult {
  session: ReplaySession
  created: boolean
  action_count: number
}

export interface Assignment {
  action_id: string
  actor_id: string
  actor_verified: boolean
  acknowledged_at_ms: number
}

export interface StaffReview {
  action_id?: string
  actor_id?: string | null
  source?: string
  requested_at_ms?: number
  [k: string]: unknown
}

/** Stage 7: "Mark as cleaned" by the assigned employee (replay time, unverified actor). */
export interface Completion {
  action_id: string
  actor_id: string
  actor_verified: boolean
  completed_at_ms: number
  verification_grace_ms: number
  verification_due_at_ms: number
}

/** Stage 7: camera verification derived by the API at the board instant. */
export interface Verification {
  status: VerificationStatus
  camera_state: string | null
  verified_at_ms: number | null
  due_at_ms: number | null
  review_since_ms: number | null
  completion_to_verification_ms: number | null
  reason: string
}

export interface DurationStats {
  count: number
  mean_ms: number | null
  median_ms: number | null
  min_ms: number | null
  max_ms: number | null
}

/** Stage 8B.1: staff completions per unverified demo actor. */
export interface ActorCompletions {
  actor_id: string
  actor_verified: boolean
  completed: number
  claim_to_completion: DurationStats
  alert_to_completion: DurationStats
}

/** Stage 7 manager summary for one replay session at the board instant (8B.1 fields optional). */
export interface WorkflowSummary {
  as_of_ms: number
  camera_verification_enabled?: boolean
  completed?: number
  closed_by_camera?: number
  repeat_alerts?: number
  alert_to_completion?: DurationStats
  completions_by_actor?: ActorCompletions[]
  verification_grace_ms: number
  alerts_opened: number
  outstanding: number
  unassigned: number
  assigned: number
  awaiting_verification: number
  requiring_review: number
  verification_unavailable: number
  completions: { staff_completed: number; camera_verified_after_staff: number; staff_only_unverified: number; camera_only: number }
  alert_to_claim: DurationStats
  assignment_to_completion: DurationStats
  completion_to_verification: DurationStats
  alert_to_ready: DurationStats
  dirty_to_ready: DurationStats
  notes: string[]
}

export interface BoardIncident {
  incident: { incident_id: string; camera_id: string; table_id: string; status: string; opened_at_ms: number | null; elapsed_since_open_ms: number | null }
  staff_status: StaffStatus
  assignment: Assignment | null
  /** Stage 7 fields; absent on an older API. */
  assignment_active?: boolean
  staff_review: StaffReview | null
  completion?: Completion | null
  verification?: Verification
  /** Stage 8B.1: the earlier completion this repeat alert belongs to. */
  repeat_of?: { incident_id: string; action_id: string; actor_id: string; actor_verified: boolean; completed_at_ms: number } | null
  visible_actions: number
  hidden_later_actions: number
}

export interface StaffBoard {
  session_id: string
  run_id: string
  camera_id: string | null
  timeline: { as_of_ms: number }
  incidents: BoardIncident[]
  /** Stage 7 (absent on an older API, which cannot store completions). */
  active_assignments?: { actor_id: string; incident_id: string; camera_id: string; table_id: string; since_ms: number }[]
  workflow?: WorkflowSummary
  /** Stage 8B.1 (absent on an older API, which always verified completions by camera). */
  camera_verification_enabled?: boolean
  actor_note: string
}

/** True when the board comes from an API that stores "Mark as cleaned" (Stage 7). */
export function supportsCompletion(board: StaffBoard | null): boolean {
  return !!board && isObject(board.workflow)
}

export interface ActionResult {
  action: { action_id: string; action_type: StaffActionType; actor_id: string; recording_ts_ms: number; idempotency_key: string }
  replayed: boolean
  state: { staff_status: StaffStatus; assignment: Assignment | null; hidden_later_actions: number }
}

/** Session ids allowed by the contract. */
export const SESSION_ID_PATTERN = /^[A-Za-z0-9_.:-]{1,64}$/

function isObject(v: unknown): v is Record<string, unknown> {
  return typeof v === 'object' && v !== null && !Array.isArray(v)
}

async function call(method: 'GET' | 'POST', path: string, body: unknown, opts: ApiOptions & { timeoutMs?: number }): Promise<unknown> {
  const url = `${(opts.baseUrl ?? DEFAULT_API_BASE).replace(/\/$/, '')}${path}`
  const doFetch: FetchLike = opts.fetchImpl ?? ((input, init) => fetch(input, init))
  const signals = [opts.signal, AbortSignal.timeout(opts.timeoutMs ?? 8000)].filter((s): s is AbortSignal => !!s)
  const signal = AbortSignal.any(signals)
  let response: Response
  try {
    response = await doFetch(url, {
      method,
      signal,
      headers: { Accept: 'application/json', ...(body ? { 'Content-Type': 'application/json' } : {}) },
      body: body ? JSON.stringify(body) : undefined,
    })
  } catch (error) {
    if (opts.signal?.aborted) throw new ApiError('aborted', 'Request was cancelled.')
    if (error instanceof DOMException && error.name === 'TimeoutError') {
      throw new ApiError('network', 'The API did not answer in time. The action may or may not be stored; RYM will check.')
    }
    throw new ApiError('network', 'The backend API is not reachable.')
  }
  const text = await response.text()
  let parsed: unknown = null
  try {
    parsed = text ? JSON.parse(text) : null
  } catch {
    throw new ApiError('payload', `The API returned a response that is not JSON (HTTP ${response.status}).`, response.status)
  }
  if (!response.ok) {
    const err = isObject(parsed) && isObject(parsed.error) ? parsed.error : null
    const code = err && typeof err.code === 'string' ? err.code : null
    const message = err && typeof err.message === 'string' ? err.message : `HTTP ${response.status}`
    const e = new ApiError('http', message, response.status, code) as ApiError & { details?: unknown }
    e.details = err?.details
    throw e
  }
  return parsed
}

const runPath = (runId: string) => `/api/v1/runs/${encodeURIComponent(runId)}`

/**
 * True when the API serves the Stage 5B.2 routes (staff actions, sessions, media).
 * GET /runs/{id}/media answers 200 with the switch on and a generic 404 with it off.
 */
export async function probeStaffSupport(runId: string, opts: ApiOptions = {}): Promise<boolean> {
  try {
    await call('GET', `${runPath(runId)}/media`, null, opts)
    return true
  } catch (e) {
    if (e instanceof ApiError && e.kind === 'http' && e.status === 404 && e.code !== 'run_not_found') return false
    throw e
  }
}

/**
 * Stage 8B.1: does this API verify completions by camera? null when the API does not say (an
 * API before 8B.1, or the 5B.2 routes off): the browser then keeps its own default.
 */
export async function fetchCameraVerification(runId: string, opts: ApiOptions = {}): Promise<boolean | null> {
  try {
    const body = await call('GET', `${runPath(runId)}/cleaning-workflow`, null, opts)
    return isObject(body) && typeof body.camera_verification_enabled === 'boolean' ? body.camera_verification_enabled : null
  } catch (e) {
    if (e instanceof ApiError && e.kind === 'http' && e.status === 404) return null
    throw e
  }
}

function checkSession(body: unknown): SessionResult {
  if (!isObject(body) || !isObject(body.session) || typeof body.session.session_id !== 'string') {
    throw new ApiError('payload', 'Replay session response has no session_id.')
  }
  return body as unknown as SessionResult
}

export async function startSession(runId: string, label: string, opts: ApiOptions = {}): Promise<SessionResult> {
  return checkSession(await call('POST', `${runPath(runId)}/replay-sessions`, { label }, opts))
}

export async function joinSession(runId: string, sessionId: string, opts: ApiOptions = {}): Promise<SessionResult> {
  return checkSession(await call('POST', `${runPath(runId)}/replay-sessions`, { session_id: sessionId }, opts))
}

export async function fetchBoard(runId: string, sessionId: string, asOfMs: number, cameraId: string, opts: ApiOptions = {}): Promise<StaffBoard> {
  const q = new URLSearchParams({ as_of_ms: String(Math.max(0, Math.round(asOfMs))), camera_id: cameraId })
  const body = await call('GET', `${runPath(runId)}/replay-sessions/${encodeURIComponent(sessionId)}/incidents?${q}`, null, opts)
  if (!isObject(body) || !Array.isArray(body.incidents) || !isObject(body.timeline) || typeof body.timeline.as_of_ms !== 'number') {
    throw new ApiError('payload', 'Staff board response is missing incidents or timeline.')
  }
  if (body.session_id !== sessionId || body.run_id !== runId) throw new ApiError('payload', 'Staff board answered for another session or run.')
  return body as unknown as StaffBoard
}

export interface ActionRequest {
  runId: string
  incidentId: string
  sessionId: string
  cameraId: string
  actionType: StaffActionType
  actorId: string
  recordingTsMs: number
  idempotencyKey: string
}

export async function postAction(req: ActionRequest, opts: ApiOptions & { timeoutMs?: number } = {}): Promise<ActionResult> {
  const body = await call(
    'POST',
    `${runPath(req.runId)}/incidents/${encodeURIComponent(req.incidentId)}/actions`,
    {
      session_id: req.sessionId,
      camera_id: req.cameraId,
      action_type: req.actionType,
      actor_id: req.actorId,
      recording_ts_ms: Math.round(req.recordingTsMs),
      idempotency_key: req.idempotencyKey,
    },
    opts,
  )
  if (!isObject(body) || !isObject(body.action) || !isObject(body.state)) throw new ApiError('payload', 'Action response is incomplete.')
  return body as unknown as ActionResult
}

function clock(ms: number): string {
  const s = Math.floor(ms / 1000)
  return `${String(Math.floor(s / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`
}

/** Human message for a refused or failed write. */
export function actionErrorMessage(e: unknown): string {
  if (!(e instanceof ApiError)) return 'The action failed.'
  const details = (e as ApiError & { details?: Record<string, unknown> }).details
  const reason = details && typeof details.reason === 'string' ? details.reason : null
  const who = details && typeof details.actor_id === 'string' ? details.actor_id : null
  if (reason === 'already_claimed') return `Already taken by ${who ?? 'another staff member'}.`
  if (reason === 'review_already_requested') return `Review was already requested${who ? ` by ${who}` : ''}.`
  if (reason === 'not_open') return 'The request is not open at this point of the replay.'
  if (reason === 'already_resolved') {
    const at = details && typeof details.resolved_at_ms === 'number' ? ` at ${clock(details.resolved_at_ms)}` : ''
    return `The camera already confirmed this table clear${at}. The task is closed; nothing to mark.`
  }
  if (reason === 'monitoring_disabled') {
    const at = details && typeof details.ended_at_ms === 'number' ? ` at ${clock(details.ended_at_ms)}` : ''
    return `Dirty monitoring was switched off for this table${at}. The request is closed without cleaning; nothing to mark.`
  }
  if (reason === 'reoccupied') {
    const at = details && typeof details.ended_at_ms === 'number' ? ` at ${clock(details.ended_at_ms)}` : ''
    return `Guests sat down${at} before the table was cleared. The request ended and needs a manager's review.`
  }
  if (reason === 'closed_unconfirmed') return 'The table pipeline closed this request without confirming a clear table. It needs a manager\'s review.'
  if (reason === 'not_assigned') return 'Take the task first; only an assigned task can be marked cleaned.'
  if (reason === 'not_assignee') return `Assigned to ${who ?? 'another staff member'}; only they can mark it cleaned.`
  if (reason === 'already_completed') return `Already marked cleaned${who ? ` by ${who}` : ''}. The task is closed.`
  if (reason === 'repeat_alert') {
    const at = details && typeof details.completed_at_ms === 'number' ? ` at ${clock(details.completed_at_ms)}` : ''
    return `This table was already marked cleaned${who ? ` by ${who}` : ''}${at} and nobody sat down since. This alert repeats the same visit.`
  }
  if (reason === 'out_of_order') return 'A later action exists in this session. Start a clean session to replay from earlier.'
  if (e.code === 'idempotency_conflict') return 'This retry differs from the original request; it was not stored.'
  if (e.code === 'replay_session_not_found') return 'This shared session no longer exists. Start or join another one.'
  if (e.kind === 'network') return e.message
  return e.message
}
