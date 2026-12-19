import { TooltipProvider } from '@/components/ui/tooltip'
import { AppHeader } from '@/components/app/AppHeader'
import { SyncChip } from '@/components/app/DataState'
import { SessionProvider } from '@/state/session'
import { ManagerView } from '@/views/ManagerView'
import { ReplayView } from '@/views/ReplayView'
import { useView, type View } from '@/views/routes'
import { StaffView } from '@/views/StaffView'

function Shell({ view }: { view: View }) {
  return (
    <div className="flex min-h-dvh flex-col">
      <a href="#main" className="sr-only focus:not-sr-only focus:absolute focus:top-2 focus:left-2 focus:rounded-md focus:bg-card focus:p-2">
        Skip to content
      </a>
      <AppHeader view={view} />
      <SyncChip testId="sync-status" srOnly />
      <div id="main" className="flex flex-1 flex-col">
        {view === 'staff' ? <StaffView /> : view === 'manager' ? <ManagerView /> : <ReplayView />}
      </div>
    </div>
  )
}

export default function App() {
  const view = useView()
  return (
    <TooltipProvider>
      <SessionProvider view={view}>
        <Shell view={view} />
      </SessionProvider>
    </TooltipProvider>
  )
}
