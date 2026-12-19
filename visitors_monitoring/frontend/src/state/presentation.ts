import { useSyncExternalStore } from 'react'

/**
 * Small presentation stores shared across views, outside the replay session:
 * - technical notes that screens hand to the Details panel (raw units, diagnostics);
 * - a one-shot request to open a recording in Replay (from Manager or Details).
 */

export interface DetailsNote {
  title: string
  rows: [string, string][]
  lines?: string[]
}

let notes: Record<string, DetailsNote> = {}
const listeners = new Set<() => void>()
const emit = () => listeners.forEach((l) => l())

export function setDetailsNote(key: string, note: DetailsNote | null): void {
  const next = { ...notes }
  if (note) next[key] = note
  else delete next[key]
  if (JSON.stringify(next) === JSON.stringify(notes)) return
  notes = next
  emit()
}

export function useDetailsNotes(): Record<string, DetailsNote> {
  return useSyncExternalStore(
    (l) => {
      listeners.add(l)
      return () => listeners.delete(l)
    },
    () => notes,
  )
}

let pendingFootage: string | null = null
const footageListeners = new Set<() => void>()

/** Ask Replay to open a verified recording of the current run at the current playhead. */
export function requestFootage(file: string): void {
  pendingFootage = file
  footageListeners.forEach((l) => l())
}

/** Called when a request arrives while Replay is mounted. Returns an unsubscribe function. */
export function onFootageRequest(listener: () => void): () => void {
  footageListeners.add(listener)
  return () => footageListeners.delete(listener)
}

/** Read and clear the pending request (Replay calls this once when it mounts). */
export function takeFootageRequest(): string | null {
  const f = pendingFootage
  pendingFootage = null
  return f
}
