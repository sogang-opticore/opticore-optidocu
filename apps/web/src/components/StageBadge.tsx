import type { WorkflowSummary } from '../api/types'
import { workflowLabel } from '../lib/format'

function tone(workflow: WorkflowSummary | undefined): string {
  if (!workflow) return 'neutral'
  if (workflow.closed) return 'done'
  if (workflow.stage === 'A5.requery') return 'warn'
  if (workflow.stage === 'A5') return workflow.report_status === 'ready_for_review' ? 'ready' : 'review'
  return 'active'
}

export function StageBadge({ workflow }: { workflow: WorkflowSummary | undefined }) {
  return <span className={`badge badge-${tone(workflow)}`}>{workflowLabel(workflow)}</span>
}
