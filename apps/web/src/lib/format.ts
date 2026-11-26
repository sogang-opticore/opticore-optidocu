import type { Intake, Me, Stage, WorkflowSummary } from '../api/types'

export const STAGE_LABELS: Record<Stage, string> = {
  A1: '검토 시작',
  A2: '요구 추출 완료',
  'A3.proposed': '배정 제안',
  'A3.confirmed': '배정 확정',
  A4: '부서 회신 중',
  A5: '회신 취합',
  'A5.requery': '재질의 중',
}

export const STAGE_ORDER: Stage[] = ['A1', 'A2', 'A3.proposed', 'A3.confirmed', 'A4', 'A5']

export function stageLabel(stage: string): string {
  return STAGE_LABELS[stage as Stage] ?? stage
}

export function workflowLabel(workflow: WorkflowSummary | undefined): string {
  if (!workflow) return '검토 전'
  if (workflow.closed) return '최종 승인'
  return stageLabel(workflow.stage)
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return '—'
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return iso
  return date.toLocaleString('ko-KR', { dateStyle: 'medium', timeStyle: 'short' })
}

export function formatBytes(size: number): string {
  if (size < 1024) return `${size} B`
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`
  return `${(size / 1024 / 1024).toFixed(1)} MB`
}

export interface IntakeRow {
  intake: Intake
  workflow?: WorkflowSummary
}

/** Received RFQs, newest first, each with its workflow when one was started. */
export function intakeRows(intakes: Intake[], workflows: WorkflowSummary[]): IntakeRow[] {
  const byIntake = new Map(workflows.map((w) => [w.intake_id, w]))
  return [...intakes]
    .sort((a, b) => b.received_at.localeCompare(a.received_at))
    .map((intake) => ({ intake, workflow: byIntake.get(intake.id) }))
}

export const ownerScopes = (me: Me) => me.scopes.filter((s) => s.is_owner)

export const isOwner = (me: Me) => me.scopes.some((s) => s.is_owner)

export function roleSummary(me: Me): string {
  const parts = me.scopes.map((s) =>
    s.is_owner ? `${s.company} ${s.division} 주관` : `${s.company} ${s.division} · ${s.my_departments.join(', ')}`,
  )
  return parts.length ? parts.join(' / ') : '배정된 범위 없음'
}
