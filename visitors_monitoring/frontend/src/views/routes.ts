import { useEffect, useState } from 'react'

/** 'replay' stays in the type for the replay engine's own components; it is no longer routed. */
export type View = 'staff' | 'manager' | 'floor' | 'replay'

/** Manager workspace views: Overview and Floor analytics share the full-recording summary. */
export const isManagerView = (view: View): boolean => view === 'manager' || view === 'floor'

const ROLE_KEY = 'rym.role' // same key as state/role.ts (read here to avoid an import cycle)

/**
 * A routed view. Replay is no longer a separate workspace: an old `#/replay` link (or any unknown
 * hash) opens the remembered role's workspace instead: Floor analytics for a manager, Floor tasks
 * otherwise. Search parameters (run, camera, session, layer) are kept.
 */
export function parseView(hash: string): View {
  const v = hash.replace(/^#\/?/, '')
  if (v === 'staff' || v === 'manager' || v === 'floor') return v
  let role: string | null = null
  try {
    role = window.localStorage.getItem(ROLE_KEY)
  } catch {
    role = null
  }
  return role === 'manager' ? 'floor' : 'staff'
}

function settle(): View {
  const view = parseView(window.location.hash)
  if (window.location.hash !== `#/${view}`) {
    const url = new URL(window.location.href)
    url.hash = `#/${view}`
    window.history.replaceState(window.history.state, '', url)
  }
  return view
}

/** Hash routing keeps every view one click (and one URL) away without a router. */
export function useView(): View {
  const [view, setView] = useState<View>(settle)
  useEffect(() => {
    const onChange = () => setView(settle())
    window.addEventListener('hashchange', onChange)
    return () => window.removeEventListener('hashchange', onChange)
  }, [])
  return view
}
