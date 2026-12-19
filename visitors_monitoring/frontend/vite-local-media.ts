/**
 * Dev/preview-only route for prepared local recordings: GET|HEAD /local-media/<file>.
 * Serves ONLY the allow-listed files below, read-only, with HTTP range support, from the
 * loopback dev server. Nothing is copied into public/ or the production build, and no
 * upload path exists. Recordings are MEVA (CC BY 4.0, Kitware Inc. and IARPA).
 *
 * Files are looked up in RYM_LOCAL_MEDIA_DIR (':'-separated folders; default
 * frontend/.local-media, git-ignored) and then in the Stage 4C render folder
 * (../outputs/stage_4c/visuals). A file with a pinned
 * SHA-256 is served only if its content matches; otherwise the route answers 404, exactly as
 * if it were absent, so the UI shows the recording as unavailable.
 */
import { createHash } from 'node:crypto'
import { closeSync, createReadStream, existsSync, openSync, readSync, statSync } from 'node:fs'
import path from 'node:path'
import type { Connect, Plugin } from 'vite'

// RYM_LOCAL_MEDIA_DIR: one or more folders (':'-separated), searched first. Defaults keep
// the checkout's own ignored folders.
const LOCAL_DIRS = (process.env.RYM_LOCAL_MEDIA_DIR ?? path.join(import.meta.dirname, '.local-media'))
  .split(':')
  .filter(Boolean)
  .map((d) => path.resolve(d))
const VISUALS = path.resolve(import.meta.dirname, '../outputs/stage_4c/visuals')

interface Allowed {
  dirs: string[]
  sha256?: string
}

const ALLOW: Record<string, Allowed> = {
  'full_main_D_selected.mp4': { dirs: [...LOCAL_DIRS, VISUALS] },
  'demo_main_D_172-230s.mp4': { dirs: [...LOCAL_DIRS, VISUALS] },
  // RYM 6A box replay of run D, 172–230 s (style A). Never transcoded; identity pinned.
  'rym_cafe_G421_D_172-230s_boxes.mp4': {
    dirs: LOCAL_DIRS,
    sha256: '2af3f54869fd47fc1c4b6d8738209b3cd278618b0bb8f8e03dfdfcca74539a29',
  },
}

const verified = new Map<string, string>() // `${file}:${size}:${mtimeMs}` -> sha256

function sha256Of(file: string): string {
  const st = statSync(file)
  const key = `${file}:${st.size}:${st.mtimeMs}`
  let digest = verified.get(key)
  if (!digest) {
    const hash = createHash('sha256')
    const fd = openSync(file, 'r')
    try {
      const buf = Buffer.allocUnsafe(1 << 20)
      let n: number
      while ((n = readSync(fd, buf, 0, buf.length, null)) > 0) hash.update(buf.subarray(0, n))
    } finally {
      closeSync(fd)
    }
    digest = hash.digest('hex')
    verified.set(key, digest)
  }
  return digest
}

/** Absolute path of an allow-listed, present and (when pinned) identity-checked file. */
export function resolveLocalMedia(name: string): string | null {
  if (!Object.hasOwn(ALLOW, name)) return null
  const entry = ALLOW[name]
  if (!entry) return null
  for (const dir of entry.dirs) {
    const file = path.join(dir, name)
    if (!existsSync(file)) continue
    if (entry.sha256 && sha256Of(file) !== entry.sha256) return null
    return file
  }
  return null
}

const handler: Connect.NextHandleFunction = (req, res, next) => {
  if (!req.url?.startsWith('/local-media/')) return next()
  if (req.method !== 'GET' && req.method !== 'HEAD') {
    res.statusCode = 405
    res.setHeader('Allow', 'GET, HEAD')
    res.end()
    return
  }
  const name = decodeURIComponent(req.url.slice('/local-media/'.length).split('?')[0] ?? '')
  const file = resolveLocalMedia(name)
  if (!file) {
    res.statusCode = 404
    res.end('Not found')
    return
  }
  const size = statSync(file).size
  res.setHeader('Content-Type', 'video/mp4')
  res.setHeader('Accept-Ranges', 'bytes')
  res.setHeader('Cache-Control', 'no-store')
  const range = /^bytes=(\d*)-(\d*)$/.exec(req.headers.range ?? '')
  if (range && (range[1] || range[2])) {
    let start: number
    let end: number
    if (range[1]) {
      start = Number(range[1])
      end = range[2] ? Math.min(Number(range[2]), size - 1) : size - 1
    } else {
      // Suffix range: the last N bytes.
      start = Math.max(0, size - Number(range[2]))
      end = size - 1
    }
    if (start > end || start >= size) {
      res.statusCode = 416
      res.setHeader('Content-Range', `bytes */${size}`)
      res.end()
      return
    }
    res.statusCode = 206
    res.setHeader('Content-Range', `bytes ${start}-${end}/${size}`)
    res.setHeader('Content-Length', String(end - start + 1))
    if (req.method === 'HEAD') return void res.end()
    createReadStream(file, { start, end }).pipe(res)
    return
  }
  res.setHeader('Content-Length', String(size))
  if (req.method === 'HEAD') return void res.end()
  createReadStream(file).pipe(res)
}

export function localMedia(): Plugin {
  return {
    name: 'rym-local-media',
    configureServer(server) {
      server.middlewares.use(handler)
    },
    configurePreviewServer(server) {
      server.middlewares.use(handler)
    },
  }
}
