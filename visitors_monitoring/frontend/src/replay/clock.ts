/**
 * One monotonic replay clock, as pure functions.
 * Run time = anchorRunMs + (now - anchorWallMs) * speed while playing.
 * `now` is a monotonic timestamp (performance.now()), never wall-clock time.
 */
export const SPEEDS = [1, 2, 5, 10] as const
export type Speed = (typeof SPEEDS)[number]

export interface ClockState {
  playing: boolean
  speed: Speed
  durationMs: number
  anchorRunMs: number
  anchorWallMs: number
}

export function createClock(durationMs: number, speed: Speed = 5): ClockState {
  return { playing: false, speed, durationMs: Math.max(0, durationMs), anchorRunMs: 0, anchorWallMs: 0 }
}

function clamp(value: number, max: number): number {
  return Math.min(max, Math.max(0, value))
}

export function currentRunMs(state: ClockState, now: number): number {
  if (!state.playing) return state.anchorRunMs
  return clamp(state.anchorRunMs + (now - state.anchorWallMs) * state.speed, state.durationMs)
}

export function isFinished(state: ClockState, now: number): boolean {
  return currentRunMs(state, now) >= state.durationMs
}

export function play(state: ClockState, now: number): ClockState {
  if (state.playing) return state
  const start = state.anchorRunMs >= state.durationMs ? 0 : state.anchorRunMs
  return { ...state, playing: true, anchorRunMs: start, anchorWallMs: now }
}

export function pause(state: ClockState, now: number): ClockState {
  if (!state.playing) return state
  return { ...state, playing: false, anchorRunMs: currentRunMs(state, now), anchorWallMs: now }
}

/** Stops at the end of the run so the playhead never runs past the duration. */
export function settle(state: ClockState, now: number): ClockState {
  return state.playing && isFinished(state, now) ? { ...pause(state, now), anchorRunMs: state.durationMs } : state
}

export function seek(state: ClockState, runMs: number, now: number): ClockState {
  return { ...state, anchorRunMs: clamp(Math.round(runMs), state.durationMs), anchorWallMs: now }
}

export function setSpeed(state: ClockState, speed: Speed, now: number): ClockState {
  return { ...state, speed, anchorRunMs: currentRunMs(state, now), anchorWallMs: now }
}

export function restart(state: ClockState, now: number): ClockState {
  return { ...state, anchorRunMs: 0, anchorWallMs: now }
}

export function setDuration(state: ClockState, durationMs: number, now: number): ClockState {
  const at = currentRunMs(state, now)
  return { ...state, durationMs: Math.max(0, durationMs), anchorRunMs: clamp(at, durationMs), anchorWallMs: now }
}
