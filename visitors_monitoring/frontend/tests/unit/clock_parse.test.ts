import { describe, expect, it } from 'vitest'
import { EventValidationError, parseEvent, parseTablePipelineJsonl } from '@/domain/parse'
import { createClock, currentRunMs, pause, play, restart, seek, setSpeed, settle } from '@/replay/clock'

describe('replay clock', () => {
  it('advances at the chosen speed and freezes on pause', () => {
    let c = play(createClock(60_000, 5), 1000)
    expect(currentRunMs(c, 2000)).toBe(5000)
    c = pause(c, 2000)
    expect(currentRunMs(c, 99_000)).toBe(5000)
  })

  it('changing speed keeps the current position', () => {
    let c = play(createClock(60_000, 1), 0)
    c = setSpeed(c, 10, 1000)
    expect(currentRunMs(c, 1000)).toBe(1000)
    expect(currentRunMs(c, 2000)).toBe(11_000)
  })

  it('clamps seeks, settles at the end and restarts from zero', () => {
    let c = createClock(60_000)
    c = seek(c, 70_000, 0)
    expect(currentRunMs(c, 0)).toBe(60_000)
    c = seek(c, -5, 0)
    expect(currentRunMs(c, 0)).toBe(0)
    c = play(c, 0)
    c = settle(c, 100_000)
    expect(c.playing).toBe(false)
    expect(currentRunMs(c, 200_000)).toBe(60_000)
    c = play(c, 200_000) // playing from the end starts over
    expect(currentRunMs(c, 200_000)).toBe(0)
    c = restart(seek(c, 30_000, 0), 0)
    expect(currentRunMs(c, 0)).toBe(0)
  })
})

describe('event validation', () => {
  const base = {
    schema_version: '1.0',
    event_id: 'e1',
    run_id: 'r1',
    camera_id: 'hall',
    ts_ms: 2000,
    source: 'table_pipeline',
    type: 'table_state',
    table_id: 'T01',
    state: 'clear',
  }

  it('accepts a valid event', () => {
    expect(parseEvent(base, 'x').event_id).toBe('e1')
  })

  it.each([
    ['float ts', { ts_ms: 2000.5 }],
    ['string ts', { ts_ms: '2000' }],
    ['bool ts', { ts_ms: true }],
    ['unknown state', { state: 'clean' }],
    ['same prev', { prev_state: 'clear' }],
    ['whitespace id', { table_id: 'T 01' }],
    ['wrong source', { source: 'visitor_pipeline' }],
    ['unknown field', { extra: 1 }],
    ['confidence', { confidence: 2 }],
  ])('rejects %s', (_name, patch) => {
    expect(() => parseEvent({ ...base, ...patch }, 'x')).toThrow(EventValidationError)
  })

  it('JSONL adapter adds schema_version and source and names the line on errors', () => {
    const line = JSON.stringify({ run_id: 'r', event_id: 'e', ts_ms: 1, camera_id: 'c', type: 'table_state', table_id: 'T1', state: 'dirty' })
    const [event] = parseTablePipelineJsonl(`\uFEFF${line}\n\n`, 'f.jsonl')
    expect(event).toMatchObject({ schema_version: '1.0', source: 'table_pipeline' })
    expect(() => parseTablePipelineJsonl(`${line}\n{"run_id":`, 'f.jsonl')).toThrow('f.jsonl:2')
    const preset = JSON.stringify({ ...JSON.parse(line), source: 'table_pipeline' })
    expect(() => parseTablePipelineJsonl(preset, 'f.jsonl')).toThrow(/must not carry 'schema_version', 'source' or 'producer_camera_id'/)
  })
})

describe('fitted video rectangle', () => {
  it('letterboxes and pillarboxes like object-fit: contain', async () => {
    const { fittedRect } = await import('@/replay/fit')
    expect(fittedRect(1000, 1000, 1280, 720)).toEqual({ x: 0, y: 218.75, w: 1000, h: 562.5 })
    expect(fittedRect(1600, 720, 1280, 720)).toEqual({ x: 160, y: 0, w: 1280, h: 720 })
    expect(fittedRect(0, 100, 1280, 720)).toBeNull()
  })
})
