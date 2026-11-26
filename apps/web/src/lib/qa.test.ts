import { describe, expect, it } from 'vitest'
import type { Intake, QaAnswer, ScopeAccess, WorkflowSummary } from '../api/types'
import { answerMeta, qaStatus, rfqChoices, searchSummary } from './qa'

const scope: ScopeAccess = { company: 'A', division: '금속부품', is_owner: true, departments: ['A-QA'], my_departments: [] }
const workflow = (intake_id: string, extra: Partial<WorkflowSummary> = {}) =>
  ({ intake_id, company: 'A', division: '금속부품', stage: 'A4', closed: false, ...extra }) as WorkflowSummary

describe('question answering screen', () => {
  it("names RFQs of the actor's scopes by customer and request number", () => {
    const intakes = [{ id: 'aaaa1111-x', customer: 'C', customer_request_id: 'REQ-C-2025-9002' }] as Intake[]
    const workflows = [workflow('aaaa1111-x', { closed: true }), workflow('bbbb2222-y'), workflow('cccc', { division: '다른 사업부' })]
    const place = { company: 'A', division: '금속부품' }
    expect(rfqChoices([scope], workflows, intakes)).toEqual([
      { id: 'aaaa1111-x', label: 'C · REQ-C-2025-9002 (최종 승인)', ...place },
      { id: 'bbbb2222-y', label: '고객 미기재 · bbbb2222 (부서 회신 중)', ...place },
    ])
    // With several scopes the label says where the RFQ belongs.
    const other = { ...scope, division: '다른 사업부' }
    expect(rfqChoices([scope, other], workflows, intakes).map((r) => r.label)).toEqual([
      'C · REQ-C-2025-9002 (최종 승인 · A 금속부품)',
      '고객 미기재 · bbbb2222 (부서 회신 중 · A 금속부품)',
      '고객 미기재 · cccc (부서 회신 중 · A 다른 사업부)',
    ])
  })

  it('summarizes the reading from whatever fields are present', () => {
    const when = (iso: string) => iso.slice(0, 10)
    const reading: Partial<QaAnswer['interpretation']> = {
      as_of: '2026-11-27T00:00:00Z',
      as_of_source: 'now',
      language: 'ko',
      codes: [],
      keywords: ['성적서'],
    }
    expect(searchSummary(reading, when)).toBe('기준 시각 2026-11-27(지금) · 언어 ko · 번호 없음 · 검색어 성적서')
    // A field renamed or dropped during a retrieval experiment must not break the page.
    expect(searchSummary({ language: 'en' }, when)).toBe('언어 en')
    expect(searchSummary(undefined, when)).toBe('')
  })

  it('leaves out missing model numbers and labels unknown statuses as they come', () => {
    const meta = { model: { provider: 'deepseek', model: 'deepseek-flash', host: '', key_configured: true, calls: 2 }, timing_ms: { total_ms: 4200 } }
    expect(answerMeta(meta)).toBe('외부 API deepseek-flash · 모델 호출 2회 · 4.2초')
    expect(answerMeta({ model: { provider: 'local', model: 'qwen2.5:3b' }, timing_ms: {} } as unknown as Pick<QaAnswer, 'model' | 'timing_ms'>)).toBe(
      '자가 모델 qwen2.5:3b',
    )
    expect(qaStatus('insufficient_evidence').label).toBe('근거 부족')
    expect(qaStatus('new_status')).toEqual({ label: 'new_status', tone: 'neutral' })
  })
})
