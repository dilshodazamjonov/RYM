/**
 * Presentation labels and verified local media for known recorded runs.
 * Labels and provenance only: no counts or results live here (those come from the API).
 * Unknown runs (e.g. future Stage 4C imports) still appear, with a generic label.
 */

export interface MediaEntry {
  /** Served by the dev server's /local-media route (never bundled, never uploaded). */
  file: string
  label: string
  /** media_position_ms = ts_ms - offsetMs (the API's rule). */
  offsetMs: number
  /** Exact checks applied when the video loads. */
  width: number
  height: number
  durationMs: number
  coverage: [number, number]
  evidence: string
  /** What is drawn into the video, and why it must not be read as dashboard figures. */
  overlayNote: string
  /** Offer this file only when the named file is not available on this machine. */
  fallbackFor?: string
  /** The default recording of the presentation (Replay and Manager open it). */
  primary?: boolean
  /** Burned-in counters disagree with the API: offered only from Details, with the warning. */
  conflictingCounters?: boolean
}

export interface EvaluationNote {
  title: string
  lines: string[]
  source: string
}

export interface RunCatalogEntry {
  runId: string
  cameraId: string
  /** Short header label, e.g. "Café · Recorded". */
  label: string
  kind: 'tables' | 'door'
  /** Generated demo data, not CV output: always labelled as a sample. */
  synthetic?: boolean
  /** Camera layout drawn under the heat layer (see data/layouts). Only with matching geometry. */
  layout?: 'G421'
  /** Known event-level caveats shown in Details (never on the main screens). */
  diagnostics?: string[]
  description: string
  /** Processed-coverage end verified from a decoder report (used when the run has no duration). */
  verifiedCoverageEndMs?: number
  coverageEvidence?: string
  media?: MediaEntry[]
  evaluation?: EvaluationNote
}

const BOX_CLIP = 'rym_cafe_G421_D_172-230s_boxes.mp4'

const D_OVERLAY_NOTE =
  "Burned-in counters come from the offline renderer: they show crossings when decided and count counter sessions differently. RYM's panels use the API."

export const RUN_CATALOG: RunCatalogEntry[] = [
  {
    runId: 'demo1',
    cameraId: 'hall',
    label: 'Table sample · Recorded',
    kind: 'tables',
    description: "Otabek's table-pipeline sample for camera hall (11 events, 3 tables). No video exists for it, so the table is illustrated.",
  },
  {
    runId: 's4c_main_D_botsort_R',
    cameraId: 'G421',
    label: 'Café · Recorded',
    kind: 'door',
    description:
      'Held-out 5-minute café recording (MEVA G421, 2018-03-07 17:20–17:25), Stage 4C pipeline D: BoT-SORT without Re-ID or camera-motion compensation, event profile R. Draft geometry.',
    layout: 'G421',
    diagnostics: [
      'The exit at 01:19 (79.7 s, track G421-3) is a known false exit: kept as a raw result.',
      'One real exit, at about 03:01 (181.2 s), was missed: the person was first detected beside the door, after the line.',
      'Track JG421-248 was lost at 04:47 (287.3 s). A lost track is not an exit.',
    ],
    verifiedCoverageEndMs: 300000,
    coverageEvidence:
      'Decoder report of the source recording (s4c_g421_main_trk_bytetrack_full, whose observations D replayed): first frame at 0 ms, 9 001 frames, decoded span 300 000 ms, end of stream reached.',
    media: [
      {
        file: 'full_main_D_selected.mp4',
        label: 'Full annotated recording (pipeline D)',
        offsetMs: 0,
        width: 1920,
        height: 1072,
        durationMs: 300033,
        coverage: [0, 300000],
        evidence:
          'Rendered by present_render.py from 2018-03-07.17-20-00.17-25-00.school.G421.r13.avi for run s4c_main_D_botsort_R with --start-ms 0 (9 001 frames, 30 fps). Burned-in clock at 3:02.0 = video 182.0 s.',
        overlayNote: D_OVERLAY_NOTE,
        conflictingCounters: true,
      },
      {
        file: BOX_CLIP,
        label: 'Café excerpt 2:52–3:50 with tracker boxes',
        offsetMs: 172000,
        width: 1920,
        height: 1072,
        durationMs: 58000,
        coverage: [172000, 230000],
        evidence:
          'RYM 6A box replay (style A) of run D: source frames 5160–6899 of 2018-03-07.17-20-00.17-25-00.school.G421.r13.avi, 1 740 frames at 30 fps, frame k = run 172 000 + k·1000/30 ms. SHA-256 2af3f548…a29, checked by the media route.',
        overlayNote:
          'Boxes mark people the tracker followed (drawn up to 67 ms late). No counters are drawn; the figures beside the video come from the live data.',
        primary: true,
      },
      {
        file: 'demo_main_D_172-230s.mp4',
        label: 'Demo excerpt 2:52–3:50 (pipeline D)',
        offsetMs: 172000,
        width: 1920,
        height: 1072,
        durationMs: 57933,
        coverage: [172000, 230000],
        evidence: 'Rendered with --start-ms 172000 --end-ms 230000 (1 738 frames). Burned-in clock reads 3:02.0 at video 10.0 s.',
        overlayNote: D_OVERLAY_NOTE,
        fallbackFor: BOX_CLIP,
        conflictingCounters: true,
      },
    ],
    evaluation: {
      title: 'Offline evaluation, whole 5-minute main clip',
      lines: [
        'Entries at the monitored right door: both labelled entries found, no false entries (baseline A: 2 false entries).',
        'Queue-to-counter transitions: 5 of 8 matched (baseline A: 3 of 8).',
        'Exits are low confidence: the one true exit was missed and one false exit was confirmed.',
        'Queue size is diagnostic only: the estimate peaked at 1 while about 3 people were visible.',
      ],
      source: 'Stage 4C verification report (docs/stage_4c_verification.md). Offline comparison against a manual reference; not a live accuracy claim.',
    },
  },
  {
    runId: 'syn_cafe_sample',
    cameraId: 'S901',
    label: 'Café sample · Synthetic',
    kind: 'door',
    synthetic: true,
    description:
      'Synthetic sample: seven scripted visitors on an invented floor plan (camera S901), generated by scripts/make_syn_cafe_sample.py and imported through the real importer. Not CV output, no footage, no evaluation.',
    verifiedCoverageEndMs: 180000,
    coverageEvidence: 'Synthetic report.json: processed coverage 0–180 000 ms.',
  },
  {
    runId: 'syn_s7_workflow',
    cameraId: 'hall',
    label: 'Cleaning test · Synthetic',
    kind: 'tables',
    synthetic: true,
    description:
      'Synthetic Stage 7 regression timeline (tests/fixtures/stage7): a camera dropout after the alert (T21), a camera confirmation before staff completion (T22) and a table the camera never confirms (T23). Hand-written, not CV output, no footage.',
  },
  {
    runId: 've3_g421_cal_final_full',
    cameraId: 'G421',
    label: 'Café calibration · Recorded',
    kind: 'door',
    layout: 'G421',
    description: 'Calibration recording (MEVA G421 16:50–16:55), original Stage 4B baseline. Its one exit was later judged false.',
  },
  {
    runId: 've3_g420_entr_final_0_60',
    cameraId: 'G420',
    label: 'Entrance G420 · Recorded',
    kind: 'door',
    description: 'Separate building entrance; the completed export has no events.',
  },
]

export function catalogEntry(runId: string | null | undefined): RunCatalogEntry | undefined {
  return RUN_CATALOG.find((e) => e.runId === runId)
}
