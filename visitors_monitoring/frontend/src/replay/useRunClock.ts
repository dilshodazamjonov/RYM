import { useCallback, useEffect, useRef, useState } from 'react'
import {
  createClock,
  currentRunMs,
  pause as pauseClock,
  play as playClock,
  restart as restartClock,
  seek as seekClock,
  setSpeed as setClockSpeed,
  settle,
  type ClockState,
  type Speed,
} from './clock'

/**
 * Footage bound to the run timeline. Run time = offsetMs + video.currentTime.
 * The offset must come from a verified clip mapping; it defaults to 0.
 */
export interface MediaBinding {
  video: HTMLVideoElement
  offsetMs: number
}

export interface RunClock {
  atMs: number
  playing: boolean
  speed: Speed
  durationMs: number
  mediaDriven: boolean
  /**
   * Increments on every jump of the playhead (seek, restart, a new run) but not on playback,
   * play, pause or a speed change. Lets observers tell forward playback from a seek.
   */
  seekCount: number
  play: () => void
  pause: () => void
  toggle: () => void
  seek: (runMs: number) => void
  setSpeed: (speed: Speed) => void
  restart: () => void
  bindMedia: (binding: MediaBinding | null) => void
}

const now = () => performance.now()

/**
 * One monotonic clock for the whole app. In illustration mode it is driven by
 * requestAnimationFrame + performance.now(); with footage it follows
 * video.currentTime, and playbackRate is set on the media exactly once per change.
 */
export function useRunClock(durationMs: number, resetKey: string, initialSpeed: Speed = 5): RunClock {
  const [clock, setClock] = useState<ClockState>(() => createClock(durationMs, initialSpeed))
  const [, setFrame] = useState(0)
  const media = useRef<MediaBinding | null>(null)
  const [mediaDriven, setMediaDriven] = useState(false)
  const [seekCount, setSeekCount] = useState(0)

  // A new run (or source) always starts clean, keeping the chosen speed.
  // Skipped on mount so a play() issued by a child during mount is not undone.
  const lastKey = useRef(`${durationMs}|${resetKey}`)
  useEffect(() => {
    const key = `${durationMs}|${resetKey}`
    if (key === lastKey.current) return
    lastKey.current = key
    setClock((c) => createClock(durationMs, c.speed))
    setSeekCount((n) => n + 1)
  }, [durationMs, resetKey])

  const readMedia = useCallback((state: ClockState): ClockState => {
    const binding = media.current
    if (!binding) return state
    const runMs = Math.min(state.durationMs, Math.max(0, binding.offsetMs + binding.video.currentTime * 1000))
    return { ...state, playing: !binding.video.paused && !binding.video.ended, anchorRunMs: Math.round(runMs), anchorWallMs: now() }
  }, [])

  useEffect(() => {
    if (!clock.playing) return
    let id = 0
    const loop = () => {
      const t = now()
      setClock((c) => (media.current ? readMedia(c) : settle(c, t)))
      setFrame((f) => (f + 1) % 1_000_000)
      id = requestAnimationFrame(loop)
    }
    id = requestAnimationFrame(loop)
    return () => cancelAnimationFrame(id)
  }, [clock.playing, readMedia])

  const play = useCallback(() => {
    const binding = media.current
    if (binding) {
      void binding.video.play().catch(() => undefined)
      setClock((c) => ({ ...readMedia(c), playing: true }))
      return
    }
    setClock((c) => playClock(c, now()))
  }, [readMedia])

  const pause = useCallback(() => {
    const binding = media.current
    if (binding) {
      binding.video.pause()
      setClock((c) => ({ ...readMedia(c), playing: false }))
      return
    }
    setClock((c) => pauseClock(c, now()))
  }, [readMedia])

  const seek = useCallback((runMs: number) => {
    const binding = media.current
    if (binding) binding.video.currentTime = Math.max(0, (runMs - binding.offsetMs) / 1000)
    setClock((c) => seekClock(c, runMs, now()))
    setSeekCount((n) => n + 1)
  }, [])

  const setSpeed = useCallback((speed: Speed) => {
    if (media.current) media.current.video.playbackRate = speed
    setClock((c) => setClockSpeed(c, speed, now()))
  }, [])

  const restart = useCallback(() => {
    const binding = media.current
    if (binding) binding.video.currentTime = 0
    setClock((c) => restartClock(c, now()))
    setSeekCount((n) => n + 1)
  }, [])

  const bindMedia = useCallback(
    (binding: MediaBinding | null) => {
      media.current?.video.pause()
      media.current = binding
      setMediaDriven(binding !== null)
      setClock((c) => {
        const paused = pauseClock(c, now())
        if (!binding) return paused
        binding.video.playbackRate = paused.speed
        binding.video.currentTime = Math.max(0, (paused.anchorRunMs - binding.offsetMs) / 1000)
        return paused
      })
    },
    [],
  )

  const atMs = Math.round(currentRunMs(clock, now()))
  const toggle = useCallback(() => (clock.playing ? pause() : play()), [clock.playing, pause, play])

  return {
    atMs,
    playing: clock.playing,
    speed: clock.speed,
    durationMs: clock.durationMs,
    mediaDriven,
    seekCount,
    play,
    pause,
    toggle,
    seek,
    setSpeed,
    restart,
    bindMedia,
  }
}
