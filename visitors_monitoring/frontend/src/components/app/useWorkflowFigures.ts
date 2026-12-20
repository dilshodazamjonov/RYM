import { workflowFromApi, workflowFromProjection, type WorkflowFigures } from '@/domain/workflow'
import { useSession } from '@/state/session'

/** Which figures the Manager can show, and from where. Null when there is nothing honest to show. */
export function useWorkflowFigures(): { figures: WorkflowFigures | null; scope: string; reason: string | null } {
  const { projection, staffMode, shared, sourceKind, cameraVerification } = useSession()
  if (staffMode === 'shared') {
    const w = shared.board?.workflow
    // The session id is technical: it is shown in Details, not on the Manager screen.
    if (w) return { figures: workflowFromApi(w), scope: 'Shared session', reason: null }
    if (shared.completionSupported === false)
      return { figures: null, scope: '', reason: 'This API does not report staff completions yet. Camera figures above are unchanged.' }
    return { figures: null, scope: '', reason: 'Loading the shared session…' }
  }
  if (staffMode === 'local' && projection) {
    return {
      figures: { ...workflowFromProjection(projection), cameraVerification },
      scope: sourceKind === 'api' ? 'This browser (shared actions are not enabled on this API)' : 'This browser’s replay actions',
      reason: null,
    }
  }
  return { figures: null, scope: '', reason: 'Join or start a shared session on Floor tasks to measure staff response.' }
}
