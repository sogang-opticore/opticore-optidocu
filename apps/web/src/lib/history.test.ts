import { describe, expect, it } from 'vitest'
import type { HistoryCase, HistoryCompanyDocument, Intake, QaChunk, WorkflowSummary } from '../api/types'
import {
  caseRecords,
  closedRecords,
  documentRecords,
  filterChoices,
  filterRecords,
  groupRecords,
  historyLink,
  hitsOf,
  matchRecords,
  MAX_TABS,
  NO_FILTER,
  parseOpen,
  searchRecords,
  snippetOf,
  withTab,
  type HistoryFilter,
} from './history'

const intake = (id: string, customer: string | null, received_at: string) =>
  ({ id, customer, customer_request_id: `REQ-${id}`, received_at, documents: [{ filename: `사양서_${id}.pdf` }] }) as unknown as Intake
const flow = (intake_id: string, closed: boolean) => ({ intake_id, closed }) as WorkflowSummary
const chunk = (case_id: string, doc_id: string, text: string, extra: Partial<QaChunk> = {}) =>
  ({
    evidence_id: `${case_id}/${doc_id}`, origin: 'history', kind: case_id ? 'historical_reply' : 'company_document', kind_label: case_id ? '과거 회신' : '사내 문서',
    title: `${doc_id} 제목`, doc_id, revision: '1', case_id, place: 'L1', similarity: null, text,
    members: [{ evidence_id: `${case_id}/${doc_id}`, chunk_id: '', document_id: '', doc_id, revision: '1', case_id, place: 'L1', text }], ...extra,
  }) as QaChunk
const pastCase = (case_id: string, customer: string, part: string, received_on: string, more: Partial<HistoryCase> = {}): HistoryCase => ({
  case_id, request: `REQ-${customer}-2025-00${case_id.slice(1)}`, customer, parts: [{ part, revision: 'A' }], programs: [], drawings: [],
  received_on, period_from: received_on, period_to: received_on, departments: ['A-QA'], topics: ['검사·품질'],
  documents: [{ doc_id: `${case_id}-QA`, revision: '1.0', kind: 'historical_reply', kind_label: '과거 회신', title: '품질 검토회신', department: 'A-QA', date: received_on, pieces: 9 }],
  ...more,
})
const standard = (doc_id: string, title: string, date: string, target = ''): HistoryCompanyDocument => ({
  doc_id, revision: '1', kind: 'company_document', kind_label: '사내 문서', title, department: '', date, pieces: 5,
  scope_kind: target ? 'specific' : 'company_wide', target, effective_from: null, effective_until: null,
})

const closed = closedRecords(
  [intake('a', '고객 B', '2026-11-18T00:00:00+09:00'), intake('b', '고객 C', '2026-11-19T00:00:00+09:00'), intake('c', null, '2025-03-01T00:00:00+09:00')],
  [flow('a', true), flow('b', false), flow('c', true)],
)
const cases = caseRecords([pastCase('H01', 'B', 'B-EM110', '2025-01-08'), pastCase('H07', 'C', 'C-CP120', '2025-04-02', { received_on: '', departments: ['A-ENG', 'A-QA'] })])
const documents = documentRecords([standard('QP-07', '초도품 검사 기준', '2025-06-01'), standard('WI-EM110', 'B-EM110 작업 표준', '2024-12-01', 'B-EM110 / DWG-B-EM110 A')])
const all = [...closed, ...cases, ...documents]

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

  it('lists registered cases and company documents with what they are about', () => {
    // The latest case first; a case without an intake document dates from its first document.
    expect(cases.map((r) => [r.open, r.title, r.customer, r.parts, r.at, r.departments, r.files])).toEqual([
      ['case:H07', 'H07 · REQ-C-2025-0007', '고객 C', ['C-CP120 A'], '2025-04-02', ['A-ENG', 'A-QA'], ['품질 검토회신']],
      ['case:H01', 'H01 · REQ-B-2025-0001', '고객 B', ['B-EM110 A'], '2025-01-08', ['A-QA'], ['품질 검토회신']],
    ])
    expect(documents.map((r) => [r.open, r.title, r.detail, r.parts, r.at])).toEqual([
      ['doc:QP-07/1', '초도품 검사 기준', 'QP-07 · 개정 1', [], '2025-06-01'],
      ['doc:WI-EM110/1', 'B-EM110 작업 표준', 'WI-EM110 · 개정 1', ['B-EM110'], '2024-12-01'],
    ])
    expect([parseOpen('rfq:a'), parseOpen('case:H07'), parseOpen('doc:QP-07/1'), parseOpen('doc:A/B/2'), parseOpen('x')]).toEqual([
      { kind: 'rfq', id: 'a', revision: '' },
      { kind: 'case', id: 'H07', revision: '' },
      { kind: 'document', id: 'QP-07', revision: '1' },
      { kind: 'document', id: 'A/B', revision: '2' },
      null,
    ])
  })

  it('finds words in the fields and inside the documents', () => {
    const hits = hitsOf([chunk('H07', 'R1', '도금 7일'), chunk('H07', 'R2', '승인 3주'), chunk('', 'QP-07', '전 치수 측정'), chunk('', 'x', '현재 RFQ', { origin: 'current_rfq' })])
    expect([...hits.keys()]).toEqual(['case:H07', 'doc:QP-07/1'])
    expect(hits.get('case:H07')).toEqual({
      snippet: '도금 7일',
      marks: [
        { n: 1, doc: 'hist:H07/R1/1', unit: 'H07/R1', quotes: ['도금 7일'], key: false },
        { n: 2, doc: 'hist:H07/R2/1', unit: 'H07/R2', quotes: ['승인 3주'], key: false },
      ],
    })
    // Found inside the documents first (with the piece found), then by the records' own fields.
    expect(searchRecords(all, 'b-em110', hits).map((r) => [r.open, r.snippet])).toEqual([
      ['case:H07', '도금 7일'],
      ['doc:QP-07/1', '전 치수 측정'],
      ['case:H01', ''],
      ['doc:WI-EM110/1', ''],
    ])
    expect(searchRecords(all, '', hits)).toBe(all)
    expect(searchRecords(all, '없는말', new Map())).toEqual([])
  })

  it('filters and groups, unknown values last', () => {
    const open = (f: Partial<HistoryFilter>) => filterRecords(all, { ...NO_FILTER, ...f }).map((r) => r.open)
    expect(open({})).toHaveLength(6)
    expect(open({ kind: 'case' })).toEqual(['case:H07', 'case:H01'])
    expect(open({ customer: '고객 B' })).toEqual(['rfq:a', 'case:H01'])
    expect(open({ year: '2025' })).toEqual(['rfq:c', 'case:H07', 'case:H01', 'doc:QP-07/1'])
    expect(open({ part: 'B-EM110' })).toEqual(['case:H01', 'doc:WI-EM110/1'])
    expect(open({ department: 'A-ENG' })).toEqual(['case:H07'])
    expect(open({ kind: 'case', department: 'A-QA', year: '2025', customer: '고객 C' })).toEqual(['case:H07'])
    expect(filterChoices(all)).toEqual({
      customers: ['고객 B', '고객 C'],
      years: ['2026', '2025', '2024'],
      parts: ['B-EM110', 'C-CP120'],
      departments: ['A-ENG', 'A-QA'],
    })
    expect(groupRecords(all, 'year').map((g) => [g.label, g.items.length])).toEqual([['2026년', 1], ['2025년', 4], ['2024년', 1]])
    expect(groupRecords(all, 'customer').map((g) => [g.label, g.items.length])).toEqual([['고객 B', 2], ['고객 C', 1], ['고객 정보 없음', 3]])
    expect(groupRecords(all, 'part').map((g) => [g.label, g.items.map((r) => r.open)])).toEqual([
      ['B-EM110', ['case:H01', 'doc:WI-EM110/1']],
      ['C-CP120', ['case:H07']],
      ['부품 정보 없음', ['rfq:a', 'rfq:c', 'doc:QP-07/1']],
    ])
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
