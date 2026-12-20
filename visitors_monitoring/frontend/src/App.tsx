import { useEffect, useState } from 'react'
import { TooltipProvider } from '@/components/ui/tooltip'
import { LandingPage } from '@/views/LandingPage'
import { RoleLanding } from '@/views/RoleLanding'
import { AppHeader } from '@/components/app/AppHeader'
import { SyncChip } from '@/components/app/DataState'
import { DemoBar, DemoEntry, DemoNotification } from '@/demo/DemoChrome'
import { DemoProvider } from '@/demo/DemoProvider'
import { SessionProvider } from '@/state/session'
import { FloorAnalyticsView } from '@/views/FloorAnalyticsView'
import { ManagerView } from '@/views/ManagerView'
import { useView, type View } from '@/views/routes'
import { StaffView } from '@/views/StaffView'

function Shell({ view }: { view: View }) {
  return (
    <div className="flex min-h-dvh flex-col">
      <a href="#main" className="sr-only focus:not-sr-only focus:absolute focus:top-2 focus:left-2 focus:rounded-md focus:bg-card focus:p-2">
        Skip to content
      </a>
      <AppHeader view={view} />
      <DemoBar view={view} />
      <DemoEntry />
      <SyncChip testId="sync-status" srOnly />
      <div id="main" className="flex flex-1 flex-col">
        {view === 'staff' ? <StaffView /> : view === 'manager' ? <ManagerView /> : <FloorAnalyticsView />}
      </div>
      <DemoNotification view={view} />
    </div>
  )
}

/**
 * Entry: the bare address is the product page; `#/start` is the workspace choice (Staff or
 * Manager); every other address opens the application directly (deep links keep working).
 */
type Entry = 'landing' | 'start' | 'app'
function entryOf(): Entry {
  if (window.location.hash === '#/start') return 'start'
  return !window.location.hash && !window.location.search ? 'landing' : 'app'
}

function useEntry(): Entry {
  const [entry, setEntry] = useState<Entry>(entryOf)
  useEffect(() => {
    const onChange = () => setEntry(entryOf())
    window.addEventListener('hashchange', onChange)
    window.addEventListener('popstate', onChange)
    return () => {
      window.removeEventListener('hashchange', onChange)
      window.removeEventListener('popstate', onChange)
    }
  }, [])
  return entry
}

export default function App() {
  const entry = useEntry()
  if (entry === 'landing') return <LandingPage />
  if (entry === 'start') return <RoleLanding />
  return <Routed />
}

function Routed() {
  const view = useView()
  return (
    <TooltipProvider>
      <SessionProvider view={view}>
        <DemoProvider view={view}>
          <Shell view={view} />
        </DemoProvider>
      </SessionProvider>
    </TooltipProvider>
  )
}
