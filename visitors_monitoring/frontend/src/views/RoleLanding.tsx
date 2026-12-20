/**
 * Workspace choice (after the product page's "Try it out"): RYM and two roles. Purely a frontend
 * choice, remembered in this browser; no sign-in.
 */
import { useState } from 'react'
import { BarChart3, ChevronRight, ListChecks } from 'lucide-react'
import { Spinner } from '@/components/ui/spinner'
import { RESTAURANT } from '@/config/restaurant'
import { cn } from '@/lib/utils'
import { roleHome, setStoredRole, type Role } from '@/state/role'

const ROLES: { role: Role; title: string; text: string; icon: typeof ListChecks }[] = [
  { role: 'staff', title: 'Staff', text: 'Manage floor tasks and cleaning requests.', icon: ListChecks },
  { role: 'manager', title: 'Manager', text: 'Monitor restaurant performance and activity.', icon: BarChart3 },
]

export function RestaurantMark({ className }: { className?: string }) {
  return (
    <span className={cn('flex items-center gap-2.5', className)} translate="no">
      {RESTAURANT.logoUrl && <img src={RESTAURANT.logoUrl} alt="" className="size-8 rounded-md object-contain" data-testid="restaurant-logo" />}
      <span className="text-[26px] leading-none font-black tracking-[-0.06em] text-foreground">RYM</span>
    </span>
  )
}

export function RoleLanding() {
  const [busy, setBusy] = useState<Role | null>(null)
  const enabled = ROLES.filter((r) => RESTAURANT.features[r.role])
  const choose = async (role: Role) => {
    setBusy(role)
    setStoredRole(role)
    window.location.assign(await roleHome(role))
  }
  return (
    <main className="grid min-h-dvh place-items-center bg-background px-4 py-10 motion-safe:animate-in motion-safe:fade-in motion-safe:duration-300" data-testid="role-landing">
      <div className="flex w-full max-w-[720px] flex-col gap-8">
        <div className="flex flex-col items-center gap-3 text-center">
          {RESTAURANT.logoUrl && <img src={RESTAURANT.logoUrl} alt="" className="size-10 rounded-md object-contain" data-testid="restaurant-logo" />}
          <h1 className="text-[44px] leading-none font-black tracking-[-0.06em] sm:text-[52px]" data-testid="restaurant-name" translate="no">
            {RESTAURANT.name}
          </h1>
          <p className="text-[17px] text-muted-foreground">Choose your workspace.</p>
        </div>
        <ul className="grid gap-4 sm:grid-cols-2">
          {enabled.map(({ role, title, text, icon: Icon }) => (
            <li key={role}>
              <button
                type="button"
                onClick={() => void choose(role)}
                disabled={busy !== null}
                data-testid={`role-${role}`}
                className="group flex h-full w-full flex-col gap-4 rounded-2xl border bg-card p-6 text-left transition-colors duration-150 hover:border-brand focus-visible:border-brand focus-visible:outline-none disabled:opacity-70"
              >
                <span className="grid size-11 place-items-center rounded-xl bg-secondary text-brand">
                  <Icon aria-hidden="true" className="size-5" />
                </span>
                <span className="flex flex-col gap-1">
                  <span className="flex items-center justify-between text-[22px] font-bold tracking-[-0.03em]">
                    {title}
                    {busy === role ? <Spinner /> : <ChevronRight aria-hidden="true" className="size-5 text-muted-foreground transition-transform duration-150 group-hover:translate-x-0.5" />}
                  </span>
                  <span className="text-[15px] text-muted-foreground">{text}</span>
                </span>
              </button>
            </li>
          ))}
        </ul>
      </div>
    </main>
  )
}
