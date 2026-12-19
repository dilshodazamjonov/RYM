import { mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { afterAll, beforeAll, describe, expect, it } from 'vitest'

const dir = mkdtempSync(path.join(tmpdir(), 'rym-media-'))
let resolveLocalMedia: (name: string) => string | null

afterAll(() => rmSync(dir, { recursive: true, force: true }))

beforeAll(async () => {
  // The route reads its folders when the module loads.
  process.env.RYM_LOCAL_MEDIA_DIR = `${dir}:${path.join(dir, 'second')}`
  ;({ resolveLocalMedia } = await import('../../vite-local-media'))
})

describe('local media route', () => {
  it('refuses a pinned clip whose content is not the verified file', () => {
    writeFileSync(path.join(dir, 'rym_cafe_G421_D_172-230s_boxes.mp4'), 'not the verified clip')
    expect(resolveLocalMedia('rym_cafe_G421_D_172-230s_boxes.mp4')).toBeNull()
  })

  it('serves only allow-listed names, never paths or prototype keys', () => {
    writeFileSync(path.join(dir, 'other.mp4'), 'x')
    expect(resolveLocalMedia('other.mp4')).toBeNull()
    expect(resolveLocalMedia('../vite.config.ts')).toBeNull()
    expect(resolveLocalMedia('constructor')).toBeNull()
  })

  it('finds an unpinned allow-listed file in the configured folders', () => {
    writeFileSync(path.join(dir, 'demo_main_D_172-230s.mp4'), 'x')
    expect(resolveLocalMedia('demo_main_D_172-230s.mp4')).toBe(path.join(dir, 'demo_main_D_172-230s.mp4'))
  })
})
