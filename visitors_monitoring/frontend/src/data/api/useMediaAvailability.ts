import { useEffect, useState } from 'react'
import type { MediaEntry } from './catalog'

export interface MediaAvailability {
  /** Recordings present on this machine, minus fallbacks whose preferred file is present. */
  offered: MediaEntry[]
  /** Catalog recordings that are not on this machine. */
  missing: MediaEntry[]
  /** Files that exist on this machine (including fallbacks that are not offered). */
  present: ReadonlySet<string>
  checking: boolean
}

/**
 * Asks the local media route (HEAD /local-media/<file>) which verified recordings exist on
 * this machine. Recordings are private local files, so a clean clone has none: the UI then
 * says so instead of offering a button that would fail.
 */
export function useMediaAvailability(media: MediaEntry[]): MediaAvailability {
  const key = media.map((m) => m.file).join('|')
  const [found, setFound] = useState<{ key: string; present: Set<string> } | null>(null)
  useEffect(() => {
    if (!key) return
    const controller = new AbortController()
    Promise.all(
      key.split('|').map((file) =>
        fetch(`/local-media/${encodeURIComponent(file)}`, { method: 'HEAD', signal: controller.signal })
          .then((r) => (r.ok ? file : null))
          .catch(() => null),
      ),
    ).then((files) => {
      if (!controller.signal.aborted) setFound({ key, present: new Set(files.filter((f): f is string => f !== null)) })
    })
    return () => controller.abort()
  }, [key])
  if (!key) return { offered: [], missing: [], present: NONE, checking: false }
  if (found?.key !== key) return { offered: [], missing: [], present: NONE, checking: true }
  return { ...splitMedia(media, found.present), present: found.present, checking: false }
}

/** Which catalog recordings to offer, given the files present on this machine. */
const NONE: ReadonlySet<string> = new Set()

export function splitMedia(media: MediaEntry[], present: ReadonlySet<string>): Pick<MediaAvailability, 'offered' | 'missing'> {
  return {
    offered: media.filter((m) => present.has(m.file) && !(m.fallbackFor && present.has(m.fallbackFor))),
    missing: media.filter((m) => !present.has(m.file) && !m.fallbackFor),
  }
}
