/**
 * Otabek's checked-in contract sample (unoccupied_tables/handoff), copied
 * byte-for-byte into src/data/fixtures. A unit test compares the copy with the
 * original when the repository checkout is available.
 *
 * This is a producer-format sample, not a recording we can show: the matching
 * clip (data/clips/sample_cafe_hall.mp4) is not in the repository. Footage can be
 * attached locally in the browser by the user; nothing is bundled.
 */
import { parseTablePipelineJsonl } from '@/domain/parse'
import { buildTimeline } from '@/domain/timeline'
import { zoneLabel } from '@/domain/format'
import type { CameraGeometry, LoadedRun, TableMeta } from '../types'
import cameraConfig from '../fixtures/contract_sample_camera_hall.json'
import jsonl from '../fixtures/contract_sample_table_events.jsonl?raw'

export const CONTRACT_SOURCE_NAME = 'sample_table_events.jsonl'
/** The timeline ends a few seconds after the last event; the file has no run duration. */
const TAIL_MS = 6_000

interface ConfigTable {
  table_id: string
  zone: string
  seat_count: number
  excluded: boolean
  table_outline: number[][]
}

export function contractGeometry(): CameraGeometry {
  return {
    clipId: cameraConfig.clip_id,
    cameraId: cameraConfig.camera_id,
    width: cameraConfig.resolution.width,
    height: cameraConfig.resolution.height,
    tables: (cameraConfig.tables as ConfigTable[]).map((t) => ({
      tableId: t.table_id,
      outline: t.table_outline.map(([x, y]) => [x ?? 0, y ?? 0] as [number, number]),
    })),
  }
}

export function loadContractRun(): LoadedRun {
  const events = parseTablePipelineJsonl(jsonl, CONTRACT_SOURCE_NAME)
  const timeline = buildTimeline(events)
  const first = timeline.events[0]
  const runId = first?.run_id ?? 'demo1'
  const cameraId = first?.camera_id ?? cameraConfig.camera_id
  const lastTs = timeline.events.at(-1)?.ts_ms ?? 0
  const durationMs = Math.ceil((lastTs + TAIL_MS) / 1000) * 1000

  const configTables = (cameraConfig.tables as ConfigTable[]).filter((t) => !t.excluded)
  const tables: TableMeta[] = configTables.map((t) => ({
    runId,
    cameraId: cameraConfig.camera_id,
    tableId: t.table_id,
    zone: zoneLabel(t.zone),
    seats: t.seat_count,
  }))
  const firstIncident = timeline.events.find((e) => e.type === 'cleaning_opened')

  return {
    provenance: {
      kind: 'contract',
      badge: 'Producer JSONL · no footage',
      detail: `Otabek's table-pipeline JSONL sample (${timeline.events.length} events, run ${runId}, camera ${cameraId}). Producer values are shown unchanged.`,
    },
    runId,
    cameraId,
    cameraIds: [cameraId],
    siteLabel: `Camera ${cameraId}`,
    title: `Contract sample · ${runId}`,
    durationMs,
    timelineLabel: `+${TAIL_MS / 1000} s illustrative tail`,
    durationNote: `Illustrative ${TAIL_MS / 1000} s tail after the last event; the sample has no recorded clip duration`,
    timeline,
    tables,
    layout: null,
    focusTableId: firstIncident && 'table_id' in firstIncident ? firstIncident.table_id : (tables[0]?.tableId ?? null),
    illustrativeShift: null,
    geometry: contractGeometry(),
  }
}
