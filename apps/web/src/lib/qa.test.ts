import { describe, expect, it } from 'vitest'
import type { Intake, QaAnswer, QaCitation, ScopeAccess, WorkflowSummary } from '../api/types'
import { answerMeta, citationGroups, QA_SCOPE, qaStatus, rfqChoices, scopeOf, searchSummary, toggleScope } from './qa'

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
    expect(qaStatus('needs_clarification').label).toBe('확인 필요')
    expect(qaStatus('new_status')).toEqual({ label: 'new_status', tone: 'neutral' })
  })

  it('maps the two source toggles onto the three search scopes', () => {
    expect(scopeOf(true, false, true)).toBe('rfq')
    expect(scopeOf(false, true, true)).toBe('history')
    expect(scopeOf(true, true, true)).toBe('both')
    // Without an RFQ the current-RFQ toggle counts for nothing; with neither source there is nothing to ask.
    expect(scopeOf(true, true, false)).toBe('history')
    expect(scopeOf(true, false, false)).toBeNull()
    expect(scopeOf(false, false, true)).toBeNull()
    expect(Object.keys(QA_SCOPE).sort()).toEqual(['both', 'history', 'rfq'])
  })

  it('keeps one source on when a toggle is pressed', () => {
    const rfqOnly = { rfq: true, history: false }
    expect(toggleScope(rfqOnly, 'history', true)).toEqual({ rfq: true, history: true })
    expect(toggleScope({ rfq: true, history: true }, 'rfq', true)).toEqual({ rfq: false, history: true })
    // Turning off the only source switches to the other one instead of leaving nothing to search.
    expect(toggleScope(rfqOnly, 'rfq', true)).toEqual({ rfq: false, history: true })
    expect(toggleScope({ rfq: false, history: true }, 'history', true)).toEqual(rfqOnly)
    expect(toggleScope(rfqOnly, 'rfq', false)).toEqual({ rfq: false, history: true })
  })

  it('lists evidence by source, the current RFQ first, and reads answers without an origin by kind', () => {
    const cite = (n: number, extra: Partial<QaCitation>) => ({ n, kind: 'company_document', quotes: [], ...extra }) as QaCitation
    const groups = citationGroups([
      cite(1, { origin: 'history' }),
      cite(2, { origin: 'current_rfq', kind: 'current_rfq' }),
      cite(3, { kind: 'historical_reply' }),
      cite(4, { kind: 'current_rfq' }),
    ])
    expect(groups.map((g) => [g.origin, g.label, g.items.map((c) => c.n)])).toEqual([
      ['current_rfq', '현재 RFQ', [2, 4]],
      ['history', '과거 업무 이력', [1, 3]],
    ])
    expect(citationGroups([cite(1, { origin: 'history' })]).map((g) => g.origin)).toEqual(['history'])
    expect(citationGroups([])).toEqual([])
    const when = (iso: string) => iso.slice(0, 10)
    expect(searchSummary({ scope: 'both', language: 'ko' }, when)).toBe('검색 범위 현재 RFQ + 과거 업무 이력 · 언어 ko')
  })
})
