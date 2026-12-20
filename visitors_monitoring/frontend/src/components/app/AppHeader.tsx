import { ArrowLeftRight, BarChart3, ListChecks, Map as MapIcon, MonitorPlay, PanelRightOpen } from 'lucide-react'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Select, SelectContent, SelectGroup, SelectItem, SelectLabel, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle, SheetTrigger } from '@/components/ui/sheet'
import { catalogEntry, RUN_CATALOG } from '@/data/api/catalog'
import { reconcile } from '@/data/api/reconcile'
import { useSession } from '@/state/session'
import { RESTAURANT } from '@/config/restaurant'
import { effectiveRole, ROLE_LABEL, roleNav, setStoredRole, useStoredRole, type Role } from '@/state/role'
import { RestaurantMark } from '@/views/RoleLanding'
import type { View } from '@/views/routes'
import { DetailsPanel } from './DetailsPanel'

const ICON: Record<View, typeof ListChecks> = { staff: ListChecks, manager: BarChart3, floor: MapIcon, replay: MonitorPlay }

export function Logo({ role }: { role: Role }) {
  return (
    <a href={`#/${role === 'staff' ? 'staff' : 'manager'}`} className="flex min-w-0 shrink items-center gap-3 rounded-lg px-0.5" aria-label={`${RESTAURANT.name} · RYM home`}>
      <RestaurantMark />
      <span className="hidden truncate text-[15px] font-semibold text-muted-foreground lg:inline" data-testid="header-restaurant">
        {RESTAURANT.name}
      </span>
    </a>
  )
}

/** Discreet role switch: back to the role choice (nothing else is cleared). */
function RoleSwitch({ role }: { role: Role }) {
  return (
    <Button
      variant="ghost"
      size="sm"
      className="text-muted-foreground"
      onClick={() => {
        setStoredRole(null)
        window.location.assign('/')
      }}
      data-testid="role-switch"
      title="Switch role"
    >
      <ArrowLeftRight data-icon="inline-start" />
      <span>{ROLE_LABEL[role]}</span>
      <span className="sr-only">: switch role</span>
    </Button>
  )
}

export function ViewNav({ view, role, className }: { view: View; role: Role; className?: string }) {
  const nav = roleNav(role)
  return (
    <nav aria-label="Views" className={cn('rounded-xl bg-secondary p-1', className)} data-role={role}>
      <ul className={cn('grid gap-1', nav.length === 3 ? 'grid-cols-3' : nav.length === 2 ? 'grid-cols-2' : 'grid-cols-1')}>
        {nav.map(({ view: v, label }) => {
          const Icon = ICON[v]
          return (
          <li key={v}>
            <a
              href={`#/${v}`}
              aria-current={view === v ? 'page' : undefined}
              className={cn(
                'flex h-10 items-center justify-center gap-2 rounded-[9px] px-4 text-[15px] font-semibold whitespace-nowrap text-muted-foreground transition-colors duration-150 hover:bg-card/70 hover:text-foreground',
                nav.length === 3 && 'px-2 text-[14px] sm:px-3 sm:text-[15px]',
                view === v && 'bg-primary text-primary-foreground hover:bg-primary hover:text-primary-foreground',
              )}
            >
              <Icon aria-hidden="true" className="size-[18px]" />
              {label}
            </a>
          </li>
          )
        })}
      </ul>
    </nav>
  )
}

const FEATURED = ['demo1', 'syn_cafe_sample', 's4c_main_D_botsort_R']

/** Scenario value: 'sample', 'contract' or 'api:<run_id>'. */
function currentScenario(sourceKind: string, runId: string | null): string {
  return sourceKind === 'api' ? `api:${runId ?? ''}` : sourceKind
}

function scenarioLabel(sourceKind: string, runId: string | null): string {
  if (sourceKind === 'sample') return 'Table sample · Illustrated'
  if (sourceKind === 'contract') return 'Table sample · Producer file'
  return catalogEntry(runId)?.label ?? (runId ? `Recorded · ${runId}` : 'Recorded · choose a run')
}

/** One clear source label that is also the quick switch. */
export function ScenarioPicker({ className }: { className?: string }) {
  const { sourceKind, setSourceKind, api } = useSession()
  const value = currentScenario(sourceKind, api.runId)
  const loaded = new Set(api.runs.map((r) => r.run_id))
  const listed = api.runsStatus === 'ready'
  // Featured runs: the table sample and the café runs. A synthetic run appears only when the
  // API has it; a real run the API lacks stays visible but disabled ("not loaded").
  const apiOptions = RUN_CATALOG.filter(
    (e) => FEATURED.includes(e.runId) && (!e.synthetic || loaded.has(e.runId)),
  )
  const extra = sourceKind === 'api' && api.runId && !apiOptions.some((e) => e.runId === api.runId) ? api.runId : null
  return (
    <Select
      value={value}
      onValueChange={(v) => {
        if (v.startsWith('api:')) {
          api.selectRun(v.slice(4))
          setSourceKind('api')
        } else setSourceKind(v as 'sample' | 'contract')
      }}
    >
      <SelectTrigger aria-label="Data source" className={cn('h-10 min-w-48 bg-card font-semibold', className)} data-testid="scenario">
        <SelectValue>{scenarioLabel(sourceKind, api.runId)}</SelectValue>
      </SelectTrigger>
      <SelectContent align="end">
        <SelectGroup>
          <SelectLabel>Recorded (local API)</SelectLabel>
          {apiOptions.map((e) => (
            <SelectItem key={e.runId} value={`api:${e.runId}`} disabled={listed && !loaded.has(e.runId) && api.runId !== e.runId}>
              {e.label}
              {listed && !loaded.has(e.runId) ? ' (not loaded)' : ''}
            </SelectItem>
          ))}
          {extra && <SelectItem value={`api:${extra}`}>{scenarioLabel('api', extra)}</SelectItem>}
        </SelectGroup>
        <SelectGroup>
          <SelectLabel>Offline</SelectLabel>
          <SelectItem value="sample">Table sample · Illustrated</SelectItem>
          <SelectItem value="contract">Table sample · Producer file</SelectItem>
        </SelectGroup>
      </SelectContent>
    </Select>
  )
}

/** Health dot for the Details button: error, mismatch, syncing or OK. */
function useHealth(): { tone: string; text: string } {
  const { sourceKind, run, loadError, analytics, projection, shared } = useSession()
  if (loadError) return { tone: 'bg-destructive', text: 'Error' }
  if (sourceKind !== 'api') return { tone: 'bg-sample', text: 'Offline data' }
  if (!run) return { tone: 'bg-unknown-edge', text: 'Loading' }
  if (analytics.status === 'error' || shared.boardError) return { tone: 'bg-destructive', text: 'API problem' }
  const r = reconcile(projection, analytics.snapshot)
  if (r.status === 'mismatch') return { tone: 'bg-check-edge', text: 'Replay and API differ' }
  return { tone: 'bg-brand', text: 'API in sync' }
}

export function DetailsButton() {
  const health = useHealth()
  return (
    <Sheet>
      <SheetTrigger asChild>
        <Button variant="outline" size="lg" className="bg-card" data-testid="details-button">
          <span aria-hidden="true" className={cn('size-2.5 rounded-full', health.tone)} />
          <PanelRightOpen data-icon="inline-start" />
          <span className="hidden sm:inline">Details</span>
          <span className="sr-only">: {health.text}</span>
        </Button>
      </SheetTrigger>
      <SheetContent side="right" className="w-full overflow-y-auto sm:max-w-md">
        <SheetHeader>
          <SheetTitle>Details</SheetTitle>
          <SheetDescription>Data source, checks against the API, shared session and diagnostics.</SheetDescription>
        </SheetHeader>
        <DetailsPanel />
      </SheetContent>
    </Sheet>
  )
}

export function AppHeader({ view }: { view: View }) {
  const role = effectiveRole(useStoredRole(), view)
  const wide = roleNav(role).length === 3
  return (
    <header className="border-b bg-card">
      <div className="mx-auto flex h-16 max-w-[1720px] items-center gap-3 px-4 sm:px-6 lg:px-8">
        <Logo role={role} />
        <ViewNav view={view} role={role} className={cn('mx-auto hidden md:block', wide ? 'w-[340px] lg:w-[500px] [&_svg]:hidden lg:[&_svg]:block' : 'w-[340px]')} />
        <div className="ml-auto flex items-center gap-1.5 md:ml-0">
          <RoleSwitch role={role} />
          <ScenarioPicker className="hidden max-w-[40vw] sm:flex" />
          <DetailsButton />
        </div>
      </div>
      <div className="border-t px-4 py-2 md:hidden">
        <ViewNav view={view} role={role} className={wide ? '[&_svg]:hidden sm:[&_svg]:block' : undefined} />
      </div>
    </header>
  )
}
