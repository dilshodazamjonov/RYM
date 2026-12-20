import { FlaskConical, TriangleAlert } from 'lucide-react'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { catalogEntry } from '@/data/api/catalog'
import { useSession } from '@/state/session'

/**
 * Shown on every table view of a scripted run: the figures illustrate the workflow only. A run with
 * real but unvalidated camera table inference says so instead: its table figures are diagnostics.
 */
export function IllustrativeNotice({ runId }: { runId: string | null | undefined }) {
  const { run } = useSession()
  const entry = catalogEntry(runId)
  if (entry?.unvalidatedTables && run !== null && run.runId === runId && run.tables.length > 0) {
    return (
      <Alert data-testid="unvalidated-notice">
        <TriangleAlert />
        <AlertTitle>Camera table inference · not validated</AlertTitle>
        <AlertDescription>
          Table states on this recording come from the table pipeline's camera inference, which has not been checked against ground truth
          (Stage 8A found most occupied states are standing people). Table figures here are diagnostics, not business results.
        </AlertDescription>
      </Alert>
    )
  }
  if (!entry?.illustrative) return null
  return (
    <Alert data-testid="illustrative-notice">
      <FlaskConical />
      <AlertTitle>Illustrative · scripted table events</AlertTitle>
      <AlertDescription>
        These events were scripted to demonstrate the cleaning workflow. They are not camera inference, so no figure here is a measured result.
      </AlertDescription>
    </Alert>
  )
}

