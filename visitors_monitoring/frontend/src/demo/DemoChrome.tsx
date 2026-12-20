/**
 * Stage 8B.2 cleaning demo, the parts shown on every view: the "Illustrated demo" bar with the way
 * back, the single in-app notification, and the error box used when the demo cannot start.
 * No operating-system notification is ever requested.
 */
import { ArrowLeft, BellRing, RefreshCw, X } from 'lucide-react'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Spinner } from '@/components/ui/spinner'
import { useSession } from '@/state/session'
import { clockLabel } from '@/domain/format'
import { cn } from '@/lib/utils'
import { isManagerView, type View } from '@/views/routes'
import { useCleaningDemo, type DemoError } from './DemoProvider'

/** Shown under the header while demo mode is on: what this is, and the way back. */
export function DemoBar({ view }: { view: View }) {
  const demo = useCleaningDemo()
  if (!demo.requested || view === 'staff') return null
  return (
    <div className="border-b bg-sample-soft/70" data-testid="demo-bar">
      <div className="mx-auto flex max-w-[1720px] flex-wrap items-center gap-x-3 gap-y-1.5 px-4 py-2 sm:px-6 lg:px-8">
        <Badge variant="sample" data-testid="demo-badge">
          Shift replay
        </Badge>
        <span className="flex-1" />
        <Button size="sm" variant="outline" className="ml-auto bg-card" onClick={demo.leave} data-testid="demo-back">
          <ArrowLeft data-icon="inline-start" />
          {demo.returnLabel ? `Back to ${demo.returnLabel}` : 'Leave demo'}
        </Button>
      </div>
    </div>
  )
}

/**
 * Offline pages (the default route shows the offline table sample): a clearly labelled way into the
 * live cleaning demo, which otherwise starts only from a visitor-only recording's Staff page and so
 * needs the café run (Stage 8E). Same start flow, same errors; the way back returns here.
 */
export function DemoEntry() {
  const demo = useCleaningDemo()
  const { sourceKind } = useSession()
  if (sourceKind === 'api' || demo.requested) return null
  const starting = demo.phase === 'starting' || demo.phase === 'switching'
  return (
    <div className="border-b bg-card" data-testid="demo-entry">
      <div className="mx-auto flex max-w-[1720px] flex-wrap items-center gap-x-3 gap-y-1.5 px-4 py-2 sm:px-6 lg:px-8">
        <p className="min-w-0 flex-1 text-[13px] text-muted-foreground sm:text-sm">
          <span className="font-semibold text-foreground">Shift replay</span> · follow one scripted cleaning request in the dining hall, shared
          with every screen that joins.
        </p>
        <Button size="sm" variant="outline" onClick={demo.start} disabled={starting} data-testid="start-cleaning-demo-offline">
          {starting && <Spinner data-icon="inline-start" />}
          {starting ? 'Starting…' : 'Start shift replay'}
        </Button>
      </div>
      {demo.error && (
        <div className="mx-auto max-w-[1720px] px-4 pb-3 sm:px-6 lg:px-8">
          <DemoErrorBox error={demo.error} onRetry={demo.start} />
        </div>
      )}
    </div>
  )
}

/**
 * One notification per request and shared session: raised by forward playback across the alert,
 * kept through polling, reloads and view changes, gone once dismissed or taken. Never steals focus.
 * Placement keeps controls reachable: Staff and Replay on desktop, top right below the demo bar
 * (over the illustration); Manager on desktop and every view on phones, at the bottom with an equal
 * spacer at the end of the page, so the header navigation, the way back and the transport are never
 * covered for good and every control can be scrolled clear of it.
 */
export function DemoNotification({ view }: { view: View }) {
  const demo = useCleaningDemo()
  const atBottom = isManagerView(view) // desktop; phones always use the bottom
  const { visible, incident, zone } = demo.notice
  // Always mounted, so screen readers announce the change when the notification appears.
  const announcement = visible ? `Table 04 needs cleaning${zone ? `, ${zone}` : ''}.` : ''
  return (
    <>
      <p className="sr-only" role="status" aria-live="polite" data-testid="demo-announcer">
        {announcement}
      </p>
      {visible && incident && (
        <section
          aria-label="Notification"
          data-testid="demo-notification"
          data-placement={atBottom ? 'bottom' : 'top'}
          className={cn(
            'fixed inset-x-2 bottom-[max(0.5rem,env(safe-area-inset-bottom))] z-50 rounded-2xl border border-check-edge bg-card shadow-xl animate-in fade-in slide-in-from-bottom-2 duration-300 sm:inset-x-auto sm:right-6 sm:w-[380px]',
            atBottom ? 'sm:bottom-6' : 'sm:top-[122px] sm:bottom-auto sm:slide-in-from-top-2',
          )}
          onKeyDown={(e) => {
            if (e.key === 'Escape') demo.dismissNotice()
          }}
        >
          <div className="flex items-start gap-3 p-4">
            <span aria-hidden="true" className="grid size-10 shrink-0 place-items-center rounded-xl bg-check-fill/70 text-check">
              <BellRing className="size-5" />
            </span>
            <div className="min-w-0 flex-1">
              <p className="text-[16px] leading-snug font-bold">Table 04 needs cleaning</p>
              <p className="tnum text-sm text-muted-foreground">
                {zone ?? 'Dining hall'} · Dining hall · alert at {clockLabel(incident.openedAtMs)}
              </p>
              <Button size="sm" className="mt-3" onClick={demo.viewTask} data-testid="demo-view-task">
                View task
              </Button>
            </div>
            <Button size="icon-sm" variant="ghost" aria-label="Dismiss notification" onClick={demo.dismissNotice} data-testid="demo-dismiss">
              <X />
            </Button>
          </div>
        </section>
      )}
      {visible && incident && (
        <div aria-hidden="true" className={cn('h-36 shrink-0', !atBottom && 'sm:hidden')} data-testid="demo-notification-spacer" />
      )}
    </>
  )
}

/** A start or join failure: what happened, a retry, and the technical text kept in a disclosure. */
export function DemoErrorBox({ error, onRetry }: { error: DemoError; onRetry: () => void }) {
  return (
    <Alert variant="destructive" data-testid="demo-error">
      <AlertTitle>{error.title}</AlertTitle>
      <AlertDescription>
        <p>{error.message}</p>
        <Button size="sm" variant="outline" className="mt-2" onClick={onRetry} data-testid="demo-retry">
          <RefreshCw data-icon="inline-start" />
          Try again
        </Button>
        {error.technical && (
          <details className="mt-2 text-xs">
            <summary className="cursor-pointer">Technical details</summary>
            <p className="mt-1 break-words" data-testid="demo-error-technical">
              {error.technical}
            </p>
          </details>
        )}
      </AlertDescription>
    </Alert>
  )
}
