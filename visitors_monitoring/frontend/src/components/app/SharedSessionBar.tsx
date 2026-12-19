import { useState } from 'react'
import { Link2, Plus, UserRound, Users } from 'lucide-react'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Spinner } from '@/components/ui/spinner'
import { useSession } from '@/state/session'

/** Shared replay session controls (API source with 5B.2 staff routes only). */
export function SharedSessionBar({ className }: { className?: string }) {
  const { sourceKind, staffMode, shared, run } = useSession()
  const [joining, setJoining] = useState(false)
  const [joinId, setJoinId] = useState('')
  const [editingName, setEditingName] = useState(false)
  const [name, setName] = useState(shared.actorId)
  const [copied, setCopied] = useState(false)
  if (sourceKind !== 'api' || !run || run.tables.length === 0) return null

  if (staffMode === 'local') {
    return (
      <p className={cn('rounded-xl border border-dashed bg-card px-3 py-2 text-[13px] text-muted-foreground', className)} data-testid="shared-off">
        Shared staff actions are not enabled on this API. Claims stay in this browser.
      </p>
    )
  }

  const copyLink = async () => {
    try {
      await navigator.clipboard.writeText(window.location.href)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1500)
    } catch {
      setCopied(false)
    }
  }

  return (
    <section
      aria-label="Shared staff session"
      data-testid="shared-session"
      data-session={shared.sessionId ?? ''}
      className={cn('flex flex-wrap items-center gap-x-3 gap-y-2 rounded-xl border bg-card px-3 py-2 text-[13px]', className)}
    >
      <Users aria-hidden="true" className="size-4 shrink-0 text-brand" />
      {staffMode === 'checking' ? (
        <span className="flex items-center gap-2 text-muted-foreground">
          <Spinner /> Connecting to the shared session…
        </span>
      ) : staffMode === 'shared' ? (
        <span className="min-w-0">
          Session <strong className="font-semibold">{shared.sessionId}</strong>
        </span>
      ) : (
        <span className="text-muted-foreground">No shared session yet. Start one to claim tasks across browsers.</span>
      )}
      {staffMode === 'shared' &&
        (editingName ? (
          <form
            className="flex items-center gap-1.5"
            onSubmit={(e) => {
              e.preventDefault()
              shared.setActorId(name)
              setEditingName(false)
            }}
          >
            <label htmlFor="actor-name" className="sr-only">
              Demo name
            </label>
            <Input id="actor-name" name="actor_name" autoComplete="off" value={name} onChange={(e) => setName(e.target.value)} className="h-8 w-40" />
            <Button size="sm" type="submit">
              Save
            </Button>
          </form>
        ) : (
          <button
            type="button"
            className="flex items-center gap-1 rounded-md px-1 text-muted-foreground hover:text-foreground"
            onClick={() => {
              setName(shared.actorId)
              setEditingName(true)
            }}
            title="Change your demo name"
          >
            <UserRound aria-hidden="true" className="size-3.5" />
            You: <span className="font-semibold text-foreground" data-testid="actor-id">{shared.actorId}</span> (unverified)
          </button>
        ))}
      <span className="ml-auto flex flex-wrap items-center gap-1.5">
        {staffMode === 'shared' && (
          <Button size="sm" variant="outline" onClick={() => void copyLink()}>
            <Link2 data-icon="inline-start" />
            {copied ? 'Link copied' : 'Copy join link'}
          </Button>
        )}
        {joining ? (
          <form
            className="flex items-center gap-1.5"
            onSubmit={(e) => {
              e.preventDefault()
              void shared.join(joinId).then(() => setJoining(false))
            }}
          >
            <label htmlFor="join-session" className="sr-only">
              Session id
            </label>
            <Input id="join-session" name="session_id" autoComplete="off" placeholder="Session id…" value={joinId} onChange={(e) => setJoinId(e.target.value)} className="h-8 w-44" />
            <Button size="sm" type="submit">
              Join
            </Button>
          </form>
        ) : (
          <Button size="sm" variant="outline" onClick={() => setJoining(true)}>
            Join session
          </Button>
        )}
        <Button size="sm" variant={staffMode === 'shared' ? 'outline' : 'default'} onClick={() => void shared.startClean()} disabled={shared.sessionState === 'joining'}>
          <Plus data-icon="inline-start" />
          {staffMode === 'shared' ? 'New clean session' : 'Start shared session'}
        </Button>
      </span>
      {(shared.sessionError || shared.boardError) && (
        <p role="alert" className="w-full font-semibold text-destructive" data-testid="shared-error">
          {shared.sessionError ?? `Staff board: ${shared.boardError}`}
        </p>
      )}
    </section>
  )
}
