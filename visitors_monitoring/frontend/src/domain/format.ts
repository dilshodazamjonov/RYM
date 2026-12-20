import type { TableState } from './events'

const pad = (n: number) => String(n).padStart(2, '0')

/** mm:ss for run-timeline milliseconds (hours roll into minutes). */
export function clockLabel(ms: number): string {
  const total = Math.max(0, Math.floor(ms / 1000))
  return `${pad(Math.floor(total / 60))}:${pad(total % 60)}`
}

/** Human duration such as "2m 14s" or "45s". */
export function durationLabel(ms: number): string {
  const total = Math.max(0, Math.round(ms / 1000))
  const m = Math.floor(total / 60)
  const s = total % 60
  if (m === 0) return `${s}s`
  if (m >= 60) return `${Math.floor(m / 60)}h ${pad(m % 60)}m`
  return `${m}m ${pad(s)}s`
}

/** "T04" -> "04", "T12" -> "12"; other identifiers are kept as they are. */
export function tableNumber(tableId: string): string {
  const match = /^T(\d+)$/i.exec(tableId)
  return match ? match[1]!.padStart(2, '0') : tableId
}

export function tableName(tableId: string): string {
  const match = /^T(\d+)$/i.exec(tableId)
  return match ? `Table ${match[1]!.padStart(2, '0')}` : tableId
}

/** Zone labels from configs may be lower case ("window"); show them in sentence case. */
export function zoneLabel(zone: string | null | undefined): string | null {
  if (!zone) return null
  const text = zone.replace(/_/g, ' ')
  return text.charAt(0).toUpperCase() + text.slice(1)
}

export const STATE_LABEL: Record<TableState, string> = {
  occupied: 'Occupied',
  clear: 'Available',
  dirty: 'Vacant, not cleared',
  unknown: 'Unknown',
}

export function reasonLabel(reason: string | null | undefined): string | null {
  if (!reason) return null
  const known: Record<string, string> = {
    initial_observation: 'First observation',
    guests_seated: 'Guests seated',
    departure_with_items: 'Guests left items behind',
    departure_clear: 'Guests left a clear table',
    camera_dropout: 'Camera view lost',
    visibility_restored: 'Camera view restored',
    dirty_threshold_exceeded: 'Uncleared past the alert threshold',
    sustained_clear_verified: 'Clear surface confirmed',
    table_cleared: 'Table cleared',
    reoccupied_before_clearing: 'Guests sat down before clearing',
    dirty_monitoring_disabled: 'Dirty monitoring switched off',
    dirty_disabled_by_system: 'Dirty monitoring switched off (pre-1.1 producer)',
    items_detected: 'Items left on an empty table',
    occlusion: 'View blocked',
    low_confidence: 'Low confidence',
  }
  return known[reason] ?? reason.replace(/_/g, ' ')
}
