import { useEffect, useRef, useState } from 'react'
import { Badge } from '@/components/ui/badge'
import { CafeMap, type Focus, type MapLayer } from '@/components/app/CafeMap'
import { DEFAULT_MAP_LAYER, useMapLayer } from '@/components/app/mapLayer'
import { AttachFootageDialog, FootageStage, type Footage } from '@/components/app/FootageStage'
import { ActivityList, VisitorCards } from '@/components/app/VisitorActivity'
import { cameraAt } from '@/data/api/analytics'
import { catalogEntry, type MediaEntry } from '@/data/api/catalog'
import { useHeatmap } from '@/data/api/useHeatmap'
import { useMediaAvailability } from '@/data/api/useMediaAvailability'
import { layoutFor } from '@/data/layouts/g421'
import { isVisitorEvent } from '@/domain/events'
import { onFootageRequest, takeFootageRequest } from '@/state/presentation'
import { useSession } from '@/state/session'

const NO_MEDIA: MediaEntry[] = []

/**
 * Café replay (40/60): entries, counter visits and recent activity at the playhead on the left;
 * the verified box-only clip (default when the playhead is inside it) or the café map on the right.
 * Other recordings are opened only from Details.
 */
export function DoorReplay() {
  const { run, sourceKind, clock, analytics, shared } = useSession()
  const runKey = `${sourceKind}:${run?.runId ?? ''}:${run?.cameraId ?? ''}`
  const entry = catalogEntry(run?.runId)
  const media = entry?.media ?? NO_MEDIA
  const avail = useMediaAvailability(media)
  const camera = avail.offered.find((m) => m.primary) ?? null
  const [attached, setAttached] = useState<{ key: string; footage: Footage } | null>(null)
  const footage = attached?.key === runKey ? attached.footage : null
  // Same URL-backed view as the Manager map: Time spent unless the link names another view.
  const [layer, setLayer] = useMapLayer()
  const [focus, setFocus] = useState<Focus>(null)
  const [wanted, setWanted] = useState<string | null>(() => takeFootageRequest())
  useEffect(() => onFootageRequest(() => setWanted(takeFootageRequest())), [])

  // Default presentation: the box-only clip, when the (paused) playhead is inside its window.
  const autoFor = useRef<string | null>(null)
  useEffect(() => {
    if (avail.checking || autoFor.current === runKey) return
    autoFor.current = runKey
    if (camera && !footage && !wanted && !clock.playing && clock.atMs >= camera.coverage[0] && clock.atMs < camera.coverage[1]) setWanted(camera.file)
  }, [avail.checking, camera, footage, wanted, clock.playing, clock.atMs, runKey])

  // Open a requested recording once availability is known (only files present on this machine).
  useEffect(() => {
    if (!wanted || avail.checking) return
    const m = media.find((x) => x.file === wanted && avail.present.has(x.file))
    if (m) setAttached({ key: runKey, footage: { url: `/local-media/${m.file}`, name: m.file, offsetMs: m.offsetMs, verified: true, expected: m } })
    setWanted(null)
  }, [wanted, avail.checking, avail.present, media, runKey])

  const snap = analytics.snapshot
  const heatEnabled = shared.support === 'supported'
  const heat = useHeatmap(heatEnabled, run?.runId ?? null, run?.cameraId ?? null, snap?.asOfMs ?? null)
  const layout = layoutFor(entry?.layout, run?.cameraId, heat.heatmap?.coverage.config)
  if (!run) return null
  const cam = snap ? cameraAt(snap, run.cameraId, run.timeline.events.some(isVisitorEvent)) : undefined
  const atMs = snap?.asOfMs ?? clock.atMs

  const watch = (tsMs: number) => {
    if (!camera) return
    clock.seek(tsMs)
    if (footage?.name !== camera.file) setWanted(camera.file)
  }
  const chooseLayer = (l: MapLayer) => {
    if (l === 'camera' && camera && clock.atMs >= camera.coverage[0] && clock.atMs < camera.coverage[1]) setWanted(camera.file)
    setLayer(l)
  }
  const target = { runId: run.runId, cameraId: run.cameraId, geometry: run.geometry, verifiedMedia: media }

  return (
    <div className="grid min-h-0 flex-1 gap-4 lg:grid-cols-[minmax(360px,2fr)_3fr]">
      <section
        aria-label="Activity at the playhead"
        className="order-2 flex min-h-0 min-w-0 flex-col gap-3 lg:order-1 lg:h-full lg:overflow-y-auto"
        data-testid="door-live"
        data-as-of={snap?.asOfMs}
        data-entries={cam?.entries}
        data-counter={cam?.cashier_visit_events}
      >
        {entry?.synthetic && (
          <Badge variant="sample" className="self-start" data-testid="synthetic-badge">
            Synthetic sample · not camera data
          </Badge>
        )}
        <VisitorCards cam={cam} focus={focus} onFocus={setFocus} entranceLabel={layout ? 'Right entrance' : 'Monitored door'} missingReason="No visitor events for this camera" />
        <ActivityList
          events={run.timeline.events}
          atMs={atMs}
          focus={focus}
          onFocus={setFocus}
          camera={camera}
          onWatch={camera ? watch : undefined}
          entryText={layout ? 'Entry at right door' : 'Entry at door'}
        />
        {!footage && (
          <div className="hidden xl:block">
            <AttachFootageDialog target={target} onAttach={(f) => setAttached({ key: runKey, footage: f })} />
          </div>
        )}
      </section>
      <div className="order-1 min-h-0 min-w-0 lg:order-2 lg:h-full" data-testid="door-stage">
        {footage ? (
          <div className="aspect-[1920/1072] w-full overflow-hidden rounded-2xl border bg-card lg:aspect-auto lg:h-full">
            <FootageStage
              footage={footage}
              target={target}
              onDetach={() => {
                setAttached(null)
                // Closing the footage returns to the map; a chosen map view (e.g. Visits by area) is kept.
                if (layer === 'camera') setLayer(DEFAULT_MAP_LAYER)
              }}
            />
          </div>
        ) : (
          <CafeMap
            layout={layout}
            heat={heat}
            heatUnavailable={heatEnabled ? null : 'this API does not serve the movement data.'}
            layer={layer}
            onLayer={chooseLayer}
            focus={focus}
            onFocus={setFocus}
            camera={camera}
            cameraMissing={!camera && avail.missing.length > 0}
            atMs={atMs}
            onWatch={camera ? watch : undefined}
            counterVisits={cam?.cashier_visit_events ?? null}
            compact
          />
        )}

      </div>
    </div>
  )
}
