// Display rules for the question-answering screen (docs/B_PIPELINE.md).
// The screen relies on status, answer, findings, citations and notice. Search details (interpretation,
// retrieved, calls, timing) may change while retrieval is tuned, so they are read defensively and shown as-is.
import type { Intake, QaAnswer, QaCitation, QaOrigin, QaScope, QaStatus, ScopeAccess, WorkflowSummary } from '../api/types'
import { workflowLabel } from './format'

export const QA_STATUS: Record<QaStatus, { label: string; tone: string }> = {
  answered: { label: '근거 있음', tone: 'done' },
  premise_conflict: { label: '전제와 다른 근거', tone: 'warn' },
  insufficient_evidence: { label: '근거 부족', tone: 'neutral' },
  evidence_only: { label: '근거만 표시', tone: 'review' },
  needs_clarification: { label: '확인 필요', tone: 'review' },
}

export const qaStatus = (status: string) => QA_STATUS[status as QaStatus] ?? { label: status, tone: 'neutral' }

// Search scope: two toggles (current RFQ, past work history) give the three scopes the backend knows.
export const QA_SCOPE: Record<QaScope, { label: string; hint: string; examples: string[] }> = {
  rfq: {
    label: '현재 RFQ',
    hint: '고른 RFQ의 원문 · 첨부 안에서만 찾습니다. 과거 업무 이력은 쓰지 않습니다.',
    examples: ['회신 기한은 언제인가요?', '포장 요구는 무엇인가요?', '도착 희망일과 수량은 어떻게 되나요?'],
  },
  history: {
    label: '과거 업무 이력',
    hint: '과거 RFQ 처리 이력 · 사내 문서에서만 찾습니다.',
    examples: ['도금 사양 검토는 어느 부서가 주관했나요?', '초도품 검사 성적서는 언제까지 제출하나요?', '외주 도금 리드타임은 며칠이었나요?'],
  },
  both: {
    label: '현재 RFQ + 과거 업무 이력',
    hint: '현재 RFQ와 과거 업무 이력을 따로 찾아, 출처를 밝혀 한 답으로 견줍니다.',
    examples: ['이 품목은 과거에 어떻게 처리했나요?', '이번 포장 요구는 과거 기준과 무엇이 다른가요?', '비슷한 요청은 어떤 부서가 검토했나요?'],
  },
}

export const ORIGIN_LABEL: Record<QaOrigin, string> = { current_rfq: '현재 RFQ', history: '과거 업무 이력' }

/** The scope the two toggles stand for; null when nothing can be searched (the form then refuses to ask). */
export function scopeOf(useRfq: boolean, useHistory: boolean, hasRfq: boolean): QaScope | null {
  const rfq = useRfq && hasRfq
  if (rfq && useHistory) return 'both'
  if (rfq) return 'rfq'
  return useHistory ? 'history' : null
}

/**
 * The toggles after one is pressed. One source always stays on: turning off the only one switches to the other,
 * and without an RFQ the past work history is the only source.
 */
export function toggleScope(current: { rfq: boolean; history: boolean }, pressed: 'rfq' | 'history', hasRfq: boolean) {
  if (!hasRfq) return { rfq: false, history: true }
  const next = { ...current, [pressed]: !current[pressed] }
  if (!next.rfq && !next.history) return pressed === 'rfq' ? { rfq: false, history: true } : { rfq: true, history: false }
  return next
}

/** Evidence grouped by source in a fixed order (current RFQ first); a source without evidence is left out. */
export function citationGroups(citations: QaCitation[]): { origin: QaOrigin; label: string; items: QaCitation[] }[] {
  const order: QaOrigin[] = ['current_rfq', 'history']
  return order
    .map((origin) => ({
      origin,
      label: ORIGIN_LABEL[origin],
      // Answers from a backend without scopes carry no origin: an RFQ quote is known by its kind, the rest is history.
      items: citations.filter((c) => (c.origin ?? (c.kind === 'current_rfq' ? 'current_rfq' : 'history')) === origin),
    }))
    .filter((group) => group.items.length > 0)
}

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
  if (reading.scope && QA_SCOPE[reading.scope]) parts.unshift(`검색 범위 ${QA_SCOPE[reading.scope].label}`)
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
