import { describe, expect, it } from 'vitest'
import { cameraAt, type AnalyticsSnapshot } from '@/data/api/analytics'
import { splitMedia } from '@/data/api/useMediaAvailability'
import { catalogEntry, RUN_CATALOG } from '@/data/api/catalog'
import { ApiError } from '@/data/api/client'
import { actionErrorMessage, postAction, probeStaffSupport, SESSION_ID_PATTERN, type ActionRequest } from '@/data/api/staff'
import type { FetchLike } from '@/data/api/client'

const req: ActionRequest = {
  runId: 'demo1',
  incidentId: 'inc_T04_76000_d086020f',
  sessionId: 'rs_1',
  cameraId: 'hall',
  actionType: 'acknowledge',
  actorId: 'staff-a',
  recordingTsMs: 80000.4,
  idempotencyKey: 'k-1',
}

describe('staff actions client', () => {
  it('sends the contract body with an integer playhead and the given idempotency key', async () => {
    let sent: Record<string, unknown> = {}
    const f: FetchLike = async (url, init) => {
      expect(url).toBe('/api/v1/runs/demo1/incidents/inc_T04_76000_d086020f/actions')
      sent = JSON.parse(String(init?.body))
      return new Response(JSON.stringify({ action: { action_id: 'a' }, replayed: false, state: { staff_status: 'assigned' } }), { status: 201 })
    }
    await postAction(req, { fetchImpl: f, baseUrl: '' })
    expect(sent).toEqual({ session_id: 'rs_1', camera_id: 'hall', action_type: 'acknowledge', actor_id: 'staff-a', recording_ts_ms: 80000, idempotency_key: 'k-1' })
  })

  it('maps contract refusals to staff-facing messages', async () => {
    const f: FetchLike = async () =>
      new Response(
        JSON.stringify({ error: { code: 'invalid_incident_action', message: 'x', details: { reason: 'already_claimed', actor_id: 'staff-b', recording_ts_ms: 80000 } } }),
        { status: 409 },
      )
    const e = await postAction(req, { fetchImpl: f, baseUrl: '' }).catch((x: unknown) => x)
    expect(e).toBeInstanceOf(ApiError)
    expect(actionErrorMessage(e)).toBe('Already taken by staff-b.')
    const timeout = new ApiError('network', 'The API did not answer in time.')
    expect(actionErrorMessage(timeout)).toContain('did not answer')
  })

  it('detects the 5B.2 routes from the media probe without treating outages as "off"', async () => {
    const on: FetchLike = async () => new Response(JSON.stringify({ run_id: 'demo1', cameras: [] }), { status: 200 })
    const off: FetchLike = async () => new Response(JSON.stringify({ error: { code: 'not_found', message: 'Not Found' } }), { status: 404 })
    const down: FetchLike = async () => {
      throw new TypeError('fetch failed')
    }
    expect(await probeStaffSupport('demo1', { fetchImpl: on, baseUrl: '' })).toBe(true)
    expect(await probeStaffSupport('demo1', { fetchImpl: off, baseUrl: '' })).toBe(false)
    await expect(probeStaffSupport('demo1', { fetchImpl: down, baseUrl: '' })).rejects.toMatchObject({ kind: 'network' })
  })

  it('accepts only contract session ids', () => {
    expect(SESSION_ID_PATTERN.test('rs_1f0c')).toBe(true)
    expect(SESSION_ID_PATTERN.test('demo-2026-12-19-a')).toBe(true)
    expect(SESSION_ID_PATTERN.test('bad id')).toBe(false)
  })
})

describe('café run catalog and empty intervals', () => {
  it('maps D media with a single documented offset per file', () => {
    const d = catalogEntry('s4c_main_D_botsort_R')!
    expect(d.media?.map((m) => [m.file, m.offsetMs, m.durationMs])).toEqual([
      ['full_main_D_selected.mp4', 0, 300033],
      ['rym_cafe_G421_D_172-230s_boxes.mp4', 172000, 58000],
      ['rym_cafe_G421_D_172-230s_boxes_web.mp4', 172000, 58000],
      ['demo_main_D_172-230s.mp4', 172000, 57933],
    ])
    // Box clip: 1 740 frames at 30 fps; video 10 s = run 182 s; entries at clip 5.0 s and 38.7 s.
    const clip = d.media![1]!
    expect(clip.coverage).toEqual([172000, 230000])
    expect(10000 + clip.offsetMs).toBe(182000)
    expect([177000, 210700].map((t) => t - clip.offsetMs)).toEqual([5000, 38700])
    // The public web copy has the same timing and is offered only when the original is absent.
    const web = d.media![2]!
    expect([web.offsetMs, web.coverage, web.fallbackFor, web.primary]).toEqual([clip.offsetMs, clip.coverage, clip.file, true])
    // The old excerpt is offered only when the box clip is absent.
    expect(d.media![3]!.fallbackFor).toBe(clip.file)
    // Calibration runs carry no D media.
    expect(catalogEntry('ve3_g421_cal_final_full')?.media).toBeUndefined()
    // Stage 7 adds one SYNTHETIC table run for cleaning-workflow regression checks; Stage 8B adds two
    // SYNTHETIC outcome runs and one real (unvalidated) table-inference run without catalog media;
    // Stage 8B.1 adds one SYNTHETIC repeat-alert / new-visit run.
    expect(RUN_CATALOG.filter((e) => e.kind === 'tables').map((e) => e.runId)).toEqual([
      'demo1',
      'syn_s7_workflow',
      'syn_s8b_producer_v1_1',
      'syn_s8b_producer_e128e89',
      'syn_s8b1_cycles',
      'tbl8b_g421_cal_1650_v11',
    ])
    expect(catalogEntry('demo1')).toMatchObject({ illustrative: true, label: 'Dining hall · Scripted' })
    const real = catalogEntry('tbl8b_g421_cal_1650_v11')!
    expect(real.synthetic).toBeUndefined()
    expect(real.label).toMatch(/Camera inference \(unvalidated\)/)
    expect(real.media).toBeUndefined()
  })

  it('a camera with later events is a valid zero before its first event; otherwise unavailable', () => {
    const snap = { visitors: { cameras: [] } } as unknown as AnalyticsSnapshot
    expect(cameraAt(snap, 'G421', true)).toMatchObject({ entries: 0, cashier_visit_events: 0 })
    expect(cameraAt(snap, 'G421', false)).toBeUndefined()
  })
})

describe('local recordings and synthetic data', () => {
  const d = catalogEntry('s4c_main_D_botsort_R')!.media!
  const files = (xs: { file: string }[]) => xs.map((m) => m.file)

  it('offers the box clip and hides the superseded excerpt when both are present', () => {
    const all = new Set(d.map((m) => m.file))
    expect(files(splitMedia(d, all).offered)).toEqual(['full_main_D_selected.mp4', 'rym_cafe_G421_D_172-230s_boxes.mp4'])
  })

  it('falls back to the old excerpt only when the box clip is missing', () => {
    const r = splitMedia(d, new Set(['full_main_D_selected.mp4', 'demo_main_D_172-230s.mp4']))
    expect(files(r.offered)).toEqual(['full_main_D_selected.mp4', 'demo_main_D_172-230s.mp4'])
    expect(files(r.missing)).toEqual(['rym_cafe_G421_D_172-230s_boxes.mp4'])
  })

  it('public site: only the web copy is served, and it is the default recording', () => {
    const r = splitMedia(d, new Set(['rym_cafe_G421_D_172-230s_boxes_web.mp4']))
    expect(files(r.offered)).toEqual(['rym_cafe_G421_D_172-230s_boxes_web.mp4'])
    expect(r.offered.find((m) => m.primary)?.offsetMs).toBe(172000)
  })

  it('reports every recording missing on a clean clone', () => {
    const r = splitMedia(d, new Set())
    expect(r.offered).toEqual([])
    expect(files(r.missing)).toEqual(['full_main_D_selected.mp4', 'rym_cafe_G421_D_172-230s_boxes.mp4'])
  })

  it('labels the generated café run as synthetic, with its own ids and no media or evaluation', () => {
    const syn = catalogEntry('syn_cafe_sample')!
    expect(syn).toMatchObject({ synthetic: true, cameraId: 'S901', kind: 'door' })
    expect(syn.label).toMatch(/Synthetic/)
    expect(syn.media).toBeUndefined()
    expect(syn.evaluation).toBeUndefined()
    expect(RUN_CATALOG.filter((e) => e.synthetic).map((e) => e.runId)).toEqual([
      'syn_cafe_sample',
      'syn_s7_workflow',
      'syn_s8b_producer_v1_1',
      'syn_s8b_producer_e128e89',
      'syn_s8b1_cycles',
    ])
    for (const id of ['syn_s8b_producer_v1_1', 'syn_s8b_producer_e128e89']) expect(catalogEntry(id)!.label).toMatch(/Synthetic/)
    const s7 = catalogEntry('syn_s7_workflow')!
    expect(s7).toMatchObject({ synthetic: true, cameraId: 'hall', kind: 'tables' })
    expect(s7.label).toMatch(/Synthetic/)
    expect(s7.media).toBeUndefined()
    expect(s7.evaluation).toBeUndefined()
  })
})
