// Display rules for the question-answering screen (docs/B_PIPELINE.md).
// The screen relies on status, answer, findings, citations and notice. Search details (interpretation,
// retrieved, calls, timing) may change while retrieval is tuned, so they are read defensively and shown as-is.
import type { Intake, QaAnswer, QaStatus, ScopeAccess, WorkflowSummary } from '../api/types'
import { workflowLabel } from './format'

export const QA_STATUS: Record<QaStatus, { label: string; tone: string }> = {
  answered: { label: '근거 있음', tone: 'done' },
  premise_conflict: { label: '전제와 다른 근거', tone: 'warn' },
  insufficient_evidence: { label: '근거 부족', tone: 'neutral' },
  evidence_only: { label: '근거만 표시', tone: 'review' },
}

export const qaStatus = (status: string) => QA_STATUS[status as QaStatus] ?? { label: status, tone: 'neutral' }

/** RFQs a question can be asked against: those of the actor's scopes, labelled by customer and request number. */
export function rfqChoices(scopes: ScopeAccess[], workflows: WorkflowSummary[], intakes: Intake[]) {
  const byId = new Map(intakes.map((i) => [i.id, i]))
  const several = scopes.length > 1
  return workflows
    .filter((w) => scopes.some((s) => s.company === w.company && s.division === w.division))
    .map((w) => {
      const intake = byId.get(w.intake_id)
      const name = [intake?.customer ?? '고객 미기재', intake?.customer_request_id ?? w.intake_id.slice(0, 8)].join(' · ')
      const where = several ? ` · ${w.company} ${w.division}` : ''
      return { id: w.intake_id, label: `${name} (${workflowLabel(w)}${where})`, company: w.company, division: w.division }
    })
}

const AS_OF_SOURCE: Record<string, string> = { request: '지정', question: '질문 속 날짜', now: '지금' }

/** One line on how the question was read, from whatever fields the backend sent. */
export function searchSummary(reading: Partial<QaAnswer['interpretation']> | null | undefined, when: (iso: string) => string) {
  if (!reading) return ''
  const parts: string[] = []
  if (reading.as_of) parts.push(`기준 시각 ${when(reading.as_of)}(${AS_OF_SOURCE[reading.as_of_source ?? ''] ?? '—'})`)
  if (reading.language) parts.push(`언어 ${reading.language}`)
  if (Array.isArray(reading.codes)) parts.push(`번호 ${reading.codes.join(', ') || '없음'}`)
  if (Array.isArray(reading.keywords)) parts.push(`검색어 ${reading.keywords.join(', ') || '질문 글'}`)
  if (reading.department) parts.push(`부서 ${reading.department}`)
  return parts.join(' · ')
}

/** Model and time line; missing numbers are left out instead of shown as 0. */
export function answerMeta(result: Pick<QaAnswer, 'model' | 'timing_ms'>): string {
  const parts: string[] = []
  const model = result.model
  if (model?.model) parts.push(`${model.provider === 'local' ? '자가 모델' : '외부 API'} ${model.model}`)
  if (typeof model?.calls === 'number') parts.push(`모델 호출 ${model.calls}회`)
  const ms = result.timing_ms?.total_ms ?? result.timing_ms?.search_ms
  if (typeof ms === 'number') parts.push(`${(ms / 1000).toFixed(1)}초`)
  return parts.join(' · ')
}
