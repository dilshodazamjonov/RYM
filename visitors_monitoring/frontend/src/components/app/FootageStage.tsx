import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { AlertTriangle, Film, X } from 'lucide-react'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Dialog, DialogClose, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, DialogTrigger } from '@/components/ui/dialog'
import { Field, FieldDescription, FieldGroup, FieldLabel } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import { tableKey } from '@/domain/events'
import { clockLabel } from '@/domain/format'
import { isEnded } from '@/domain/projection'
import type { CameraGeometry } from '@/data/types'
import type { MediaEntry } from '@/data/api/catalog'
import { fittedRect } from '@/replay/fit'
import { useSession } from '@/state/session'
import { TONE_SVG, staffClosedIncident, tableTone } from './status'

export interface Footage {
  url: string
  name: string
  offsetMs: number
  /** The user confirmed the file belongs to this run and camera. */
  verified: boolean
  /** Prepared recording from the run catalog; its offset and metadata are authoritative. */
  expected?: MediaEntry
}

export interface FootageTarget {
  runId: string
  cameraId: string
  geometry: CameraGeometry | null
  /** Verified recordings for this run. When present, only these files are accepted. */
  verifiedMedia?: MediaEntry[]
}

/**
 * Footage stays in the browser. Attaching requires confirming the run and
 * camera; the stage then checks resolution (when the camera geometry is known)
 * and that the clip covers the run's events before it drives the clock.
 */
export function AttachFootageDialog({ target, onAttach }: { target: FootageTarget; onAttach: (f: Footage) => void }) {
  const [file, setFile] = useState<File | null>(null)
  const [offset, setOffset] = useState('0')
  const [verified, setVerified] = useState(false)
  const offsetMs = Number(offset)
  const offsetValid = offset.trim() !== '' && Number.isInteger(offsetMs) && offsetMs >= 0
  const { geometry } = target
  return (
    <Dialog>
      <DialogTrigger asChild>
        <Button variant="outline" size="lg" className="bg-card/95">
          <Film data-icon="inline-start" />
          Attach footage
        </Button>
      </DialogTrigger>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Attach local footage</DialogTitle>
          <DialogDescription>
            The file stays in this browser and is never uploaded. It must be the recording of run <strong>{target.runId}</strong>, camera{' '}
            <strong>{target.cameraId}</strong>
            {geometry ? ` (clip ${geometry.clipId}, ${geometry.width}×${geometry.height})` : ''}. Footage whose resolution or length does
            not fit this run is refused.
          </DialogDescription>
        </DialogHeader>
        <FieldGroup>
          <Field>
            <FieldLabel htmlFor="footage-file">Video file</FieldLabel>
            <Input id="footage-file" name="footage_file" type="file" accept="video/*" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
          </Field>
          <Field data-invalid={!offsetValid || undefined}>
            <FieldLabel htmlFor="footage-offset">Clip offset (ms)</FieldLabel>
            <Input
              id="footage-offset"
              name="clip_offset_ms"
              autoComplete="off"
              inputMode="numeric"
              value={offset}
              aria-invalid={!offsetValid || undefined}
              onChange={(e) => setOffset(e.target.value)}
            />
            <FieldDescription>Run time = offset + video time. Use the documented offset; 0 when the clip starts at the run start.</FieldDescription>
          </Field>
          <Field orientation="horizontal">
            <Checkbox id="footage-verified" checked={verified} onCheckedChange={(v) => setVerified(v === true)} />
            <FieldLabel htmlFor="footage-verified" className="font-normal">
              This is the recording of run {target.runId}, camera {target.cameraId}, aligned at this offset
            </FieldLabel>
          </Field>
        </FieldGroup>
        <DialogFooter>
          <DialogClose asChild>
            <Button variant="outline" size="lg">
              Cancel
            </Button>
          </DialogClose>
          <DialogClose asChild>
            <Button
              size="lg"
              disabled={!file || !offsetValid || !verified}
              onClick={() => file && onAttach({ url: URL.createObjectURL(file), name: file.name, offsetMs, verified })}
            >
              Attach footage
            </Button>
          </DialogClose>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

type Check = { state: 'checking' } | { state: 'ok' } | { state: 'refused'; reason: string }

/** Footage on the run timeline with normalized table outlines on the fitted video rectangle. */
export function FootageStage({ footage, target, onDetach }: { footage: Footage; target: FootageTarget; onDetach: () => void }) {
  const { clock, run, projection } = useSession()
  const box = useRef<HTMLDivElement>(null)
  const video = useRef<HTMLVideoElement>(null)
  const [rect, setRect] = useState<ReturnType<typeof fittedRect>>(null)
  const [check, setCheck] = useState<Check>({ state: 'checking' })
  const bindMedia = clock.bindMedia
  const lastEventMs = run?.timeline.events.at(-1)?.ts_ms ?? 0
  const { geometry } = target
  // A user-picked file on a run with verified recordings must be one of them (by name and
  // metadata); its offset comes from the manifest, never from the form, so it applies once.
  const verified = useMemo(() => target.verifiedMedia ?? [], [target.verifiedMedia])
  const manifest = useMemo(() => footage.expected ?? verified.find((m) => m.file === footage.name), [footage, verified])
  const offsetMs = manifest ? manifest.offsetMs : footage.offsetMs

  useEffect(() => {
    const v = video.current
    if (!v) return
    const onMeta = () => {
      if (verified.length > 0 && !manifest) {
        setCheck({
          state: 'refused',
          reason: `Only the verified recordings of this run can be used (${verified.map((m) => m.file).join(', ')}). A clip with the same camera or resolution is not proof that it shows this recording.`,
        })
        return
      }
      if (manifest) {
        const durationOk = Math.abs(v.duration * 1000 - manifest.durationMs) <= 20 // under one frame at 30 fps
        if (v.videoWidth !== manifest.width || v.videoHeight !== manifest.height || !durationOk) {
          setCheck({
            state: 'refused',
            reason: `This file is ${v.videoWidth}×${v.videoHeight}, ${(v.duration).toFixed(2)} s; the verified ${manifest.file} is ${manifest.width}×${manifest.height}, ${(manifest.durationMs / 1000).toFixed(2)} s.`,
          })
          return
        }
        setCheck({ state: 'ok' })
        return
      }
      if (v.videoWidth === 0 || v.videoHeight === 0) {
        setCheck({ state: 'refused', reason: 'The file has no video track this browser can decode.' })
        return
      }
      if (geometry && (v.videoWidth !== geometry.width || v.videoHeight !== geometry.height)) {
        setCheck({
          state: 'refused',
          reason: `This video is ${v.videoWidth}×${v.videoHeight}; camera ${geometry.cameraId} records ${geometry.width}×${geometry.height}. It is not this camera's footage.`,
        })
        return
      }
      const endMs = offsetMs + v.duration * 1000
      if (!Number.isFinite(endMs) || endMs < lastEventMs) {
        setCheck({
          state: 'refused',
          reason: `The clip ends at ${clockLabel(endMs)} run time, before the run's last event at ${clockLabel(lastEventMs)}. Time alignment cannot be confirmed.`,
        })
        return
      }
      setCheck({ state: 'ok' })
    }
    const onError = () =>
      setCheck({
        state: 'refused',
        reason: 'This browser cannot decode the file (for example MPEG-4 Part 2 "mp4v"). Use an H.264 or VP9 copy of the same recording.',
      })
    v.addEventListener('loadedmetadata', onMeta)
    v.addEventListener('error', onError)
    if (v.readyState >= 1) onMeta()
    return () => {
      v.removeEventListener('loadedmetadata', onMeta)
      v.removeEventListener('error', onError)
    }
  }, [footage, geometry, lastEventMs, manifest, verified, offsetMs])

  useEffect(() => {
    const el = video.current
    if (!el || check.state !== 'ok') return
    bindMedia({ video: el, offsetMs })
    return () => bindMedia(null)
  }, [footage, bindMedia, check.state, offsetMs])

  useLayoutEffect(() => {
    const el = box.current
    const v = video.current
    if (!el || !v) return
    const update = () => setRect(fittedRect(el.clientWidth, el.clientHeight, v.videoWidth, v.videoHeight))
    const observer = new ResizeObserver(update)
    observer.observe(el)
    v.addEventListener('loadedmetadata', update)
    update()
    return () => {
      observer.disconnect()
      v.removeEventListener('loadedmetadata', update)
    }
  }, [footage])

  const showOverlay = check.state === 'ok' && geometry && rect && run && projection
  return (
    <div ref={box} className="relative h-full w-full bg-[#0f1f1d]" data-testid="footage" data-check={check.state} data-offset={offsetMs}>
      <video
        ref={video}
        src={footage.url}
        muted
        playsInline
        preload="auto"
        aria-label={`Local footage for run ${target.runId}, camera ${target.cameraId}`}
        className="absolute inset-0 size-full object-contain"
      />
      {showOverlay && (
        <svg
          className="pointer-events-none absolute"
          style={{ left: rect.x, top: rect.y, width: rect.w, height: rect.h }}
          viewBox="0 0 1 1"
          preserveAspectRatio="none"
          aria-hidden="true"
        >
          {geometry.tables.map((t) => {
            const view = projection.tables.get(tableKey(run.runId, run.cameraId, t.tableId))
            const incident = projection.incidents.find((i) => i.tableId === t.tableId && !isEnded(i.status))
            const closed = incident ? undefined : staffClosedIncident(projection.incidents, view, t.tableId)
            const [, edge] = TONE_SVG[tableTone(view, incident, closed)]
            return (
              <polygon
                key={t.tableId}
                points={t.outline.map(([x, y]) => `${x},${y}`).join(' ')}
                fill={edge}
                fillOpacity={0.18}
                stroke={edge}
                strokeWidth={3}
                vectorEffect="non-scaling-stroke"
              />
            )
          })}
        </svg>
      )}
      {check.state === 'refused' && (
        <div className="absolute inset-0 grid place-items-center bg-[#0f1f1d]/85 p-6" data-testid="footage-refused">
          <Alert className="max-w-lg">
            <AlertTriangle />
            <AlertTitle>Footage not used</AlertTitle>
            <AlertDescription>{check.reason}</AlertDescription>
          </Alert>
        </div>
      )}
      <div className="absolute top-3 left-3 flex flex-wrap items-center gap-2">
        <Badge variant="live">
          {manifest ? `Recording · ${manifest.label}` : `Local footage · run ${target.runId} · camera ${target.cameraId}`}
        </Badge>
        {check.state === 'ok' && !geometry && !manifest && <Badge variant="sample">No table geometry · no overlays</Badge>}
      </div>
      {check.state === 'ok' && manifest && (
        <p className="absolute bottom-3 left-3 max-w-[70%] rounded-lg bg-[#0f1f1d]/85 px-3 py-2 text-xs text-white" data-testid="overlay-note">
          {manifest.overlayNote}
          {manifest.offsetMs > 0 ? ` This excerpt covers ${clockLabel(manifest.coverage[0])}–${clockLabel(manifest.coverage[1])} only.` : ''}
        </p>
      )}
      <Button variant="secondary" size="lg" className="absolute top-3 right-3" onClick={onDetach}>
        <X data-icon="inline-start" />
        Detach
      </Button>
    </div>
  )
}
