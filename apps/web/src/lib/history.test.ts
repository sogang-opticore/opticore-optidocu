import { describe, expect, it } from 'vitest'
import type { Intake, QaChunk, WorkflowSummary } from '../api/types'
import { closedRecords, filterRecords, foundRecords, groupRecords, historyLink, matchRecords, MAX_TABS, snippetOf, withTab } from './history'

const intake = (id: string, customer: string | null, received_at: string) =>
  ({ id, customer, customer_request_id: `REQ-${id}`, received_at, documents: [{ filename: `사양서_${id}.pdf` }] }) as unknown as Intake
const flow = (intake_id: string, closed: boolean) => ({ intake_id, closed }) as WorkflowSummary
const chunk = (case_id: string, doc_id: string, text: string, extra: Partial<QaChunk> = {}) =>
  ({
    evidence_id: `${case_id}/${doc_id}`, origin: 'history', kind: case_id ? 'historical_reply' : 'company_document', kind_label: case_id ? '과거 회신' : '사내 문서',
    title: `${doc_id} 제목`, doc_id, revision: '1', case_id, place: 'L1', similarity: null, text,
    members: [{ evidence_id: `${case_id}/${doc_id}`, chunk_id: '', document_id: '', doc_id, revision: '1', case_id, place: 'L1', text }], ...extra,
  }) as QaChunk

const closed = closedRecords(
  [intake('a', '고객 B', '2026-11-18T00:00:00+09:00'), intake('b', '고객 C', '2026-11-19T00:00:00+09:00'), intake('c', null, '2025-03-01T00:00:00+09:00')],
  [flow('a', true), flow('b', false), flow('c', true)],
)

describe('past work history', () => {
  it('turns finished RFQs into records', () => {
    expect(closed.map((r) => [r.open, r.title, r.customer, r.files])).toEqual([
      ['rfq:a', 'REQ-a', '고객 B', ['사양서_a.pdf']],
      ['rfq:c', 'REQ-c', '', ['사양서_c.pdf']],
    ])
    expect(matchRecords(closed, '고객 b').map((r) => r.open)).toEqual(['rfq:a'])
    expect(matchRecords(closed, '사양서 req-c').map((r) => r.open)).toEqual(['rfq:c'])
    expect(matchRecords(closed, '')).toHaveLength(2)
  })

  it('puts search results together by case, and company documents by themselves', () => {
    const found = foundRecords([chunk('H07', 'R1', '도금 7일'), chunk('H07', 'R2', '승인 3주'), chunk('', 'QP-07', '전 치수 측정'), chunk('', 'x', '현재 RFQ', { origin: 'current_rfq' })])
    expect(found.map((r) => [r.open, r.kind, r.title, r.files])).toEqual([
      ['case:H07', 'case', 'H07', ['R1 제목', 'R2 제목']],
      ['doc:QP-07/1', 'document', 'QP-07 제목', ['QP-07 제목']],
    ])
    expect(found[0].snippet).toBe('도금 7일')
  })

  it('filters and groups, unknown values last', () => {
    const all = [...closed, ...foundRecords([chunk('H07', 'R1', '글')])]
    const open = (f: Partial<Parameters<typeof filterRecords>[1]>) => filterRecords(all, { kind: '', customer: '', year: '', ...f }).map((r) => r.open)
    expect([open({}).length, open({ kind: 'case' }), open({ customer: '고객 B' }), open({ year: '2025' })]).toEqual([3, ['case:H07'], ['rfq:a'], ['rfq:c']])
    expect(groupRecords(all, 'year').map((g) => [g.label, g.items.length])).toEqual([['2026년', 1], ['2025년', 1], ['시기 정보 없음', 1]])
    expect(groupRecords(all, 'customer').map((g) => g.label)).toEqual(['고객 B', '고객 정보 없음'])
    expect(groupRecords(all, 'none')).toEqual([{ label: '', items: all }])
    expect(groupRecords([], 'none')).toEqual([])
  })

  it('keeps the words in the address and the opened records as tabs', () => {
    expect(historyLink('case:H07', '도금 사양')).toBe('/history?q=%EB%8F%84%EA%B8%88+%EC%82%AC%EC%96%91&open=case%3AH07')
    expect(historyLink('')).toBe('/history')
    const tab = (open: string) => ({ open, title: open, words: '' })
    expect(withTab([tab('a')], tab('a'))).toHaveLength(1)
    const many = Array.from({ length: MAX_TABS }, (_, i) => tab(String(i)))
    expect(withTab(many, tab('new')).map((t) => t.open)).toEqual(['1', '2', '3', '4', '5', '6', '7', 'new'])
  })

  it('cuts a snippet around the words and marks them', () => {
    expect(snippetOf('외주 도금은 7일', '도금')).toEqual([
      { text: '외주 ', hit: false },
      { text: '도금', hit: true },
      { text: '은 7일', hit: false },
    ])
    expect(snippetOf('가나다', '')).toEqual([{ text: '가나다', hit: false }])
    const long = snippetOf(`${'앞'.repeat(200)} 도금 ${'뒤'.repeat(200)}`, '도금', 60)
    expect(long.map((p) => p.text).join('').startsWith('…')).toBe(true)
    expect(long.some((p) => p.hit)).toBe(true)
    expect(snippetOf('글', '없음')).toEqual([{ text: '글', hit: false }])
  })
})
