/**
 * Stage 8F role selection: a frontend experience only (no accounts, passwords or permissions).
 * The chosen role is kept in this browser; deep links still open any view.
 */
import { useSyncExternalStore } from 'react'
import { RESTAURANT } from '@/config/restaurant'
import { DEFAULT_API_BASE } from '@/data/api/client'
import { isManagerView, type View } from '@/views/routes'

export type Role = 'staff' | 'manager'
const KEY = 'rym.role'
const listeners = new Set<() => void>()

export function storedRole(): Role | null {
  try {
    const v = window.localStorage.getItem(KEY)
    return v === 'staff' || v === 'manager' ? v : null
  } catch {
    return null
  }
}

export function setStoredRole(role: Role | null): void {
  try {
    if (role) window.localStorage.setItem(KEY, role)
    else window.localStorage.removeItem(KEY)
  } catch {
    /* private mode: the choice lasts for this page only */
  }
  listeners.forEach((l) => l())
}

const subscribe = (l: () => void) => {
  listeners.add(l)
  return () => listeners.delete(l)
}

export function useStoredRole(): Role | null {
  return useSyncExternalStore(subscribe, storedRole, () => null)
}

/** The role in effect: the stored choice, else inferred from the view a deep link opened. */
export function effectiveRole(stored: Role | null, view: View): Role {
  if (stored) return stored
  return isManagerView(view) ? 'manager' : 'staff'
}

export const ROLE_LABEL: Record<Role, string> = { staff: 'Staff', manager: 'Manager' }

/** Navigation per role (Replay only when enabled). Manager: Overview, Floor analytics, Replay. */
export function roleNav(role: Role): { view: View; label: string }[] {
  const main: { view: View; label: string }[] =
    role === 'staff'
      ? [{ view: 'staff', label: 'Floor tasks' }]
      : [
          { view: 'manager', label: 'Overview' },
          { view: 'floor', label: 'Floor analytics' },
        ]
  return RESTAURANT.features.replay ? [...main, { view: 'replay', label: 'Replay' }] : main
}

/** The home URL of a role: the first configured run the API has, else the offline view. */
export async function roleHome(role: Role): Promise<string> {
  const view = role === 'staff' ? 'staff' : 'manager'
  try {
    const ctrl = new AbortController()
    const timer = window.setTimeout(() => ctrl.abort(), 3000)
    const res = await fetch(`${DEFAULT_API_BASE}/api/v1/runs?limit=200`, { signal: ctrl.signal })
    window.clearTimeout(timer)
    if (res.ok) {
      const ids = new Set(((await res.json()) as { items?: { run_id: string }[] }).items?.map((r) => r.run_id) ?? [])
      const home = RESTAURANT.home.find((h) => ids.has(h.run))
      if (home) return `/?source=api&run=${encodeURIComponent(home.run)}&camera=${encodeURIComponent(home.camera)}#/${view}`
    }
  } catch {
    /* API unreachable: the offline view */
  }
  return `/#/${view}`
}
