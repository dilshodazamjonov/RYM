import { useEffect } from 'react'
import { TooltipProvider } from '@/components/ui/tooltip'
import { Spinner } from '@/components/ui/spinner'
import { roleHome, storedRole } from '@/state/role'
import { RoleLanding } from '@/views/RoleLanding'
import { AppHeader } from '@/components/app/AppHeader'
import { SyncChip } from '@/components/app/DataState'
import { DemoBar, DemoEntry, DemoNotification } from '@/demo/DemoChrome'
import { DemoProvider } from '@/demo/DemoProvider'
import { SessionProvider } from '@/state/session'
import { FloorAnalyticsView } from '@/views/FloorAnalyticsView'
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
      <DemoBar view={view} />
      <DemoEntry />
      <SyncChip testId="sync-status" srOnly />
      <div id="main" className="flex flex-1 flex-col">
        {view === 'staff' ? <StaffView /> : view === 'manager' ? <ManagerView /> : view === 'floor' ? <FloorAnalyticsView /> : <ReplayView />}
      </div>
      <DemoNotification view={view} />
    </div>
  )
}

/** The bare address (no view, no parameters) is the role choice; any deep link opens directly. */
const bareAddress = () => !window.location.hash && !window.location.search

/** A remembered role on the bare address goes straight to that role's home. */
function RoleRedirect({ role }: { role: 'staff' | 'manager' }) {
  useEffect(() => {
    void roleHome(role).then((url) => window.location.replace(url))
  }, [role])
  return (
    <main className="grid min-h-dvh place-items-center text-muted-foreground" data-testid="role-redirect">
      <Spinner />
    </main>
  )
}

export default function App() {
  if (bareAddress()) {
    const role = storedRole()
    return role ? <RoleRedirect role={role} /> : <RoleLanding />
  }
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
