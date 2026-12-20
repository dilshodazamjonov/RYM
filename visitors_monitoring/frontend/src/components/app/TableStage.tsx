/**
 * The table illustration of a run (Replay and the Staff cleaning demo share it), so both views
 * always show the same state at the playhead, including after a rewind.
 *
 * Stage 8B.2: a staff completion (MVP) clears the illustrated dishes and reads
 * "Completed · Staff confirmed" until guests sit down again. This changes the drawing only: the
 * camera's raw observations (and any real footage) are never altered. An open request
 * highlights the table in amber.
 */
import { useCleaningDemo } from '@/demo/DemoProvider'
import { ShiftStage } from './ShiftStage'
import { useEffect, useState } from 'react'
import { Film } from 'lucide-react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { AttachFootageDialog, FootageStage, type Footage } from '@/components/app/FootageStage'
import { TableScene } from '@/components/app/TableScene'
import { clockLabel, tableName } from '@/domain/format'
import { useSession } from '@/state/session'
import { useTableFocus } from './tableFocus'
import { catalogEntry, type MediaEntry } from '@/data/api/catalog'
import { useMediaAvailability } from '@/data/api/useMediaAvailability'

const NO_MEDIA: MediaEntry[] = []

export function TableStage({ allowFootage = true }: { allowFootage?: boolean }) {
  // Stage 8F: the shift replay never shows the illustration; café footage or the schematic instead.
  const shift = useCleaningDemo().active
  const { run, sourceKind } = useSession()
  const focus = useTableFocus()
  const runKey = `${sourceKind}:${run?.runId ?? ''}:${run?.cameraId ?? ''}`
  const [attached, setAttached] = useState<{ key: string; footage: Footage } | null>(null)
  const footage = attached && attached.key === runKey ? attached.footage : null
  const setFootage = (f: Footage | null) => setAttached(f ? { key: runKey, footage: f } : null)
  // The object URL belongs to this state: revoke it when replaced, detached or unmounted.
  useEffect(() => {
    if (!footage) return
    return () => {
      if (footage.url.startsWith('blob:')) URL.revokeObjectURL(footage.url)
    }
  }, [footage])
  const entry = sourceKind === 'api' ? catalogEntry(run?.runId) : undefined
  const media = entry?.media ?? NO_MEDIA
  const avail = useMediaAvailability(media)
  // Renders whose burned-in counters disagree with the API open only from Details.
  const offered = avail.offered.filter((m) => !m.conflictingCounters)
  const { missing, checking } = avail
  if (shift) return <ShiftStage />
  if (!run) return null

  const target = { runId: run.runId, cameraId: run.cameraId, geometry: run.geometry, verifiedMedia: media }
  const footageAllowed = allowFootage && (run.geometry !== null || sourceKind === 'api')
  if (footage && footageAllowed) {
    return <FootageStage footage={footage} target={target} onDetach={() => setFootage(null)} />
  }
  return (
    <div className="relative h-full w-full" data-testid="scene" data-state={focus?.table?.state ?? 'none'} data-staff-cleared={focus?.staffCleared || undefined}>
      {focus ? (
        <TableScene
          state={focus.table?.state ?? 'unknown'}
          observed={(focus.table?.sinceMs ?? null) !== null}
          cameraLost={focus.table?.reason === 'camera_dropout'}
          accent={focus.tone}
          staffCleared={focus.staffCleared}
          highlight={focus.highlight}
          className="absolute inset-0"
        />
      ) : null}
      {focus ? null : (
        <div className="grid h-full place-items-center bg-muted p-6 text-center text-muted-foreground">
          <div className="flex max-w-sm flex-col items-center gap-3">
            {entry?.synthetic && (
              <Badge variant="sample" data-testid="synthetic-badge">
                Synthetic sample · not camera data
              </Badge>
            )}
            <p className="text-[17px] font-semibold text-foreground">No table events in this run</p>
            <p className="text-sm" data-testid="media-state" data-media={checking ? 'checking' : offered.length ? 'available' : missing.length ? 'missing' : 'none'}>
              {offered.length
                ? 'Play the verified recording to follow this run.'
                : missing.length && !checking
                  ? 'The verified recording of this run is not on this machine (it stays local and is never committed). Open Manager for its visitor events.'
                  : entry?.synthetic
                    ? 'This synthetic sample has no footage. Open Manager for its visitor events and movement heatmap.'
                    : 'Open Manager for its visitor events.'}{' '}
              Nothing is illustrated without table events.
            </p>
            {offered.map((m) => (
              <Button
                key={m.file}
                size="lg"
                variant={m.offsetMs === 0 ? 'default' : 'outline'}
                className={m.offsetMs === 0 ? '' : 'hidden sm:inline-flex'}
                onClick={() => setFootage({ url: `/local-media/${m.file}`, name: m.file, offsetMs: m.offsetMs, verified: true, expected: m })}
              >
                <Film data-icon="inline-start" />
                {m.offsetMs === 0 ? 'Play the recording' : m.label}
              </Button>
            ))}
          </div>
        </div>
      )}
      {focus && (
        // One stack, so the two labels never overlap (Stage 8B.2).
        <div className="absolute top-3 left-3 flex max-w-[calc(100%-140px)] flex-col items-start gap-1.5 sm:top-4 sm:left-4">
          <span className="rounded-lg bg-primary px-3 py-1.5 text-[13px] font-semibold text-primary-foreground">Illustration, not camera footage</span>
          {catalogEntry(run.runId)?.illustrative && (
            <Badge variant="sample" className="hidden h-auto max-w-full py-1 whitespace-normal sm:inline-flex" data-testid="illustrative-badge">
              Illustrative · scripted events, not camera inference
            </Badge>
          )}
        </div>
      )}
      {focus && run.focusTableId && (
        <SceneClock tableId={run.focusTableId} />
      )}
      {focus && (
        <p
          className="absolute bottom-3 left-1/2 flex max-w-[calc(100%-24px)] -translate-x-1/2 items-center gap-2.5 rounded-xl bg-primary px-4 py-2.5 text-[15px] font-semibold text-primary-foreground shadow-lg sm:bottom-5 sm:text-[17px]"
          data-testid="scene-status"
          data-staff-cleared={focus.staffCleared || undefined}
        >
          <span aria-hidden="true" className="size-3 shrink-0 rounded-full transition-colors duration-200" style={{ background: focus.dot }} />
          <span className="truncate">{focus.phase}</span>
        </p>
      )}
      {/* Announce phase changes only, not the ticking timer. */}
      <p className="sr-only" aria-live="polite">
        {focus ? focus.phase.split(' · ')[0] : ''}
      </p>
      {footageAllowed && (
        <div className="absolute right-3 bottom-3 flex flex-col items-end gap-2">
          {(focus ? offered : []).map((m) => (
            <Button
              key={m.file}
              size="lg"
              className={m.offsetMs === 0 ? '' : 'bg-card/95 text-foreground hover:bg-card'}
              variant={m.offsetMs === 0 ? 'default' : 'outline'}
              onClick={() => setFootage({ url: `/local-media/${m.file}`, name: m.file, offsetMs: m.offsetMs, verified: true, expected: m })}
            >
              <Film data-icon="inline-start" />
              {m.offsetMs === 0 ? 'Play the recording' : m.label}
            </Button>
          ))}
          <div className="hidden xl:block">
            <AttachFootageDialog target={target} onAttach={setFootage} />
          </div>
        </div>
      )}
    </div>
  )
}

function SceneClock({ tableId }: { tableId: string }) {
  const { clock } = useSession()
  return (
    <span className="tnum absolute top-3 right-3 rounded-lg bg-primary px-3 py-1.5 text-[14px] font-semibold text-primary-foreground sm:top-4 sm:right-4">
      <span className="hidden sm:inline">{tableName(tableId)} · </span>
      {clockLabel(clock.atMs)}
    </span>
  )
}
