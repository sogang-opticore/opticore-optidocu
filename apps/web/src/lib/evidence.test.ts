import { describe, expect, it } from 'vitest'
import type { HistoryDocument, IntakeChunks, QaAnswer, QaChunk, QaCitation } from '../api/types'
import {
  citedHistory,
  contextOf,
  findQuote,
  historyDoc,
  historyDocs,
  markLeaf,
  marksOf,
  preferWhole,
  rfqDocs,
  sentences,
  stepMark,
  tripleOf,
  type Leaf,
  type Mark,
} from './evidence'

const unit = (id: string, text: string) => ({ id, text, place: '', table: false })
const mark = (unitId: string, quotes: string[], n = 1): Mark => ({ n, doc: 'd', unit: unitId, quotes, key: false })
const flat = (leaf: Leaf, marks: Mark[]) =>
  [...markLeaf(leaf, marks)].flatMap(([id, pieces]) => pieces.filter((p) => p.kind !== 'plain').map((p) => [id, p.kind, p.text.trim(), p.n.join()]))

describe('sentences', () => {
  it('ends at Korean endings, not after a note number', () => {
    expect(sentences('표면 처리는 도금으로 한다. 염수 분무는 720시간이다.').map((s) => s.text)).toEqual([
      '표면 처리는 도금으로 한다.',
      '염수 분무는 720시간이다.',
    ])
    expect(sentences('주기 3. 장착면 평면도 0.1 이하.').map((s) => s.text)).toEqual(['주기 3. 장착면 평면도 0.1 이하.'])
    expect(sentences('첫 줄\n둘째 줄').map((s) => s.text)).toEqual(['첫 줄', '둘째 줄'])
    expect(sentences('')).toEqual([])
  })

  it('finds a quote despite different white space', () => {
    expect(findQuote('막 두께는  8 µm\n이상', '막 두께는 8 µm 이상')).toEqual({ start: 0, end: 14 })
    expect(findQuote('다른 글', '없는 글')).toBeNull()
    expect(findQuote('글', '')).toBeNull()
  })
})

describe('evidence with one sentence before and after', () => {
  const leaf: Leaf = { label: '4쪽', units: [unit('a', '앞 문장이다. 근거 문장이다. 뒤 문장이다.'), unit('b', '다음 조각이다. 그다음이다.')] }

  it('marks the quote and its neighbours inside one piece', () => {
    expect(flat(leaf, [mark('a', ['근거 문장이다.'])])).toEqual([
      ['a', 'near', '앞 문장이다.', '1'],
      ['a', 'quote', '근거 문장이다.', '1'],
      ['a', 'near', '뒤 문장이다.', '1'],
    ])
  })

  it('takes the neighbour from the next piece of the same page at the edge', () => {
    expect(flat(leaf, [mark('a', ['뒤 문장이다.'])])).toEqual([
      ['a', 'near', '근거 문장이다.', '1'],
      ['a', 'quote', '뒤 문장이다.', '1'],
      ['b', 'near', '다음 조각이다.', '1'],
    ])
  })

  it('highlights the whole sentence when the quote is a part of it, and quotes win over neighbours', () => {
    expect(flat(leaf, [mark('a', ['근거 문장'], 1), mark('a', ['뒤 문장이다.'], 2)])).toEqual([
      ['a', 'near', '앞 문장이다.', '1'],
      ['a', 'quote', '근거 문장이다.', '1'],
      ['a', 'quote', '뒤 문장이다.', '2'],
      ['b', 'near', '다음 조각이다.', '2'],
    ])
  })

  it('keeps every character of the text', () => {
    const pieces = markLeaf(leaf, [mark('a', ['근거 문장이다.'])])
    expect(leaf.units.map((u) => pieces.get(u.id)!.map((p) => p.text).join(''))).toEqual(leaf.units.map((u) => u.text))
  })

  it('gives the three sentences for the evidence list', () => {
    const doc = { key: 'd', origin: 'history' as const, name: '', detail: '', format: '', leaves: [leaf], partial: true, caseId: '' }
    expect(tripleOf([doc], mark('a', ['근거 문장이다.']), '근거 문장이다.')).toEqual({ before: '앞 문장이다.', quote: '근거 문장이다.', after: '뒤 문장이다.' })
    expect(tripleOf([doc], mark('a', []), '앞 문장이다.')).toEqual({ before: '', quote: '앞 문장이다.', after: '근거 문장이다.' })
    // Nothing to place it on: the quote alone.
    expect(tripleOf([], undefined, '인용')).toEqual({ before: '', quote: '인용', after: '' })
  })
})

describe('documents beside the chatbot', () => {
  const data = {
    intake_id: 'i',
    documents: [
      { document_id: 'd1', filename: '사양서.pdf', file_format: 'pdf', status: 'processed', title: '기술사양서', detail: '', reason: null },
      { document_id: 'd2', filename: '깨진.xlsx', file_format: 'xlsx', status: 'failed', title: '', detail: '읽지 못했습니다', reason: 'x' },
    ],
    chunks: [
      { document_id: 'd1', chunk: { chunk_id: 'c1', kind: 'paragraph', section: [], text: '첫 쪽이다.' }, origins: [{ kind: 'page', page: 1 }] },
      { document_id: 'd1', chunk: { chunk_id: 'c2', kind: 'paragraph', section: [], text: '성적서는 14일 전까지 제출한다.' }, origins: [{ kind: 'page', page: 7 }] },
      { document_id: 'd1', chunk: { chunk_id: 'c3', kind: 'table_row', section: [], text: '항목 | 값' }, origins: [{ kind: 'page', page: 7 }] },
    ],
  } as unknown as IntakeChunks
  const cite = (n: number, extra: Partial<QaCitation>) => ({ n, quotes: [], case_id: '', doc_id: '', revision: '', title: '', ...extra }) as QaCitation

  it('groups the chunks of an RFQ by page in reading order', () => {
    const docs = rfqDocs(data)
    expect(docs.map((d) => [d.name, d.leaves.map((l) => [l.label, l.units.map((u) => u.id)])])).toEqual([
      ['사양서.pdf', [['1쪽', ['c1']], ['7쪽', ['c2', 'c3']]]],
      ['깨진.xlsx', []],
    ])
    expect(docs[1].detail).toBe('읽지 못했습니다')
    expect(docs[0].leaves[1].units[1].table).toBe(true)
    expect(rfqDocs(null)).toEqual([])
  })

  it('puts current-RFQ and history citations on their documents', () => {
    const chunk = {
      evidence_id: 'h1', origin: 'history', kind: 'historical_reply', kind_label: '과거 회신', title: '도금 회신', doc_id: 'R1', revision: '1', case_id: 'H07',
      place: '2번째 문단', similarity: 0.9, text: '', members: [{ evidence_id: 'h1', chunk_id: '', document_id: '', doc_id: 'R1', revision: '1', case_id: 'H07', place: 'L3', text: '외주 도금은 7일이 걸렸다. 승인은 3주였다.' }],
    } as QaChunk
    const citations = [
      cite(1, { origin: 'current_rfq', kind: 'current_rfq', document_id: 'd1', chunk_id: 'c2', quotes: ['성적서는 14일 전까지 제출한다.'] }),
      cite(2, { origin: 'history', kind: 'historical_reply', evidence_id: 'h1', doc_id: 'R1', revision: '1', case_id: 'H07', quotes: ['승인은 3주였다.'] }),
      // Not among the found pieces: shown with its quote alone.
      cite(3, { origin: 'history', kind: 'company_document', kind_label: '사내 문서', evidence_id: 'p9', doc_id: 'QP-07', revision: '3', title: '검사 절차', quotes: ['측정은 5일이다.'] }),
      cite(4, { origin: 'current_rfq', kind: 'current_rfq', document_id: 'gone', chunk_id: 'x', quotes: ['?'] }),
    ]
    const docs = [...rfqDocs(data), ...historyDocs([chunk], citations)]
    expect(docs.map((d) => [d.key, d.partial])).toEqual([['rfq:d1', false], ['rfq:d2', false], ['hist:H07/R1/1', true], ['hist:/QP-07/3', true]])
    const result = { citations, key_citation: { n: 2, quote: '승인은 3주였다.' } } as QaAnswer
    const marks = marksOf(result, docs)
    expect(marks.map((m) => [m.n, m.doc, m.unit, m.key])).toEqual([
      [1, 'rfq:d1', 'c2', false],
      [2, 'hist:H07/R1/1', 'h1', true],
      [3, 'hist:/QP-07/3', 'p9', false],
    ])
    expect(tripleOf(docs, marks[1], '승인은 3주였다.')).toEqual({ before: '외주 도금은 7일이 걸렸다.', quote: '승인은 3주였다.', after: '' })
  })

  it('reads a cited past document whole and marks the cited piece by its evidence ID', () => {
    const document = {
      case_id: 'H07', doc_id: 'H07-QA', revision: '1.0', kind: 'historical_reply', kind_label: '과거 회신', title: '품질 검토회신',
      department: 'A-QA', date: '2025-04-03', source_name: 'quality-review.md', pieces: 3,
      texts: [
        { evidence_id: 'H-1', section: '검사', place: 'L9', piece: 'paragraph', text: '초도품은 전 치수를 측정했다. 성적서는 출하 전에 냈다.' },
        { evidence_id: 'H-2', section: '검사', place: 'L11', piece: 'table_row', text: '항목: 시편 · 수량: 5개' },
        { evidence_id: 'H-3', section: '', place: 'L20', piece: 'paragraph', text: '끝.' },
      ],
    } as HistoryDocument
    const doc = historyDoc(document)
    expect([doc.key, doc.name, doc.detail, doc.partial, doc.caseId]).toEqual([
      'hist:H07/H07-QA/1.0', 'H07 · 품질 검토회신', '과거 회신 · H07-QA · 개정 1.0 · A-QA · 2025-04-03', false, 'H07',
    ])
    expect(historyDoc(document, true).name).toBe('품질 검토회신')
    expect(doc.leaves.map((l) => [l.label, l.units.map((u) => [u.id, u.table])])).toEqual([
      ['검사', [['H-1', false], ['H-2', true]]],
      ['본문', [['H-3', false]]],
    ])
    const cite = (n: number, fields: Partial<QaCitation>) => ({ n, origin: 'history', quotes: [], ...fields }) as QaCitation
    const citations = [
      cite(1, { evidence_id: 'H-1', case_id: 'H07', doc_id: 'H07-QA', revision: '1.0', quotes: ['성적서는 출하 전에 냈다.'] }),
      cite(2, { evidence_id: 'H-2', case_id: 'H07', doc_id: 'H07-QA', revision: '1.0', quotes: ['항목: 시편 · 수량: 5개'] }),
      cite(3, { evidence_id: 'X', case_id: '', doc_id: 'QP-07', revision: '3', quotes: ['전 치수'] }),
      cite(4, { origin: 'current_rfq', doc_id: 'request.md' }),
    ]
    expect(citedHistory(citations)).toEqual([
      { case_id: 'H07', doc_id: 'H07-QA', revision: '1.0' },
      { case_id: '', doc_id: 'QP-07', revision: '3' },
    ])
    // The whole document replaces the pieces the answer carried; a document that was not read keeps its pieces.
    const docs = preferWhole([doc], historyDocs([], citations))
    expect(docs.map((d) => [d.key, d.partial])).toEqual([['hist:H07/H07-QA/1.0', false], ['hist:/QP-07/3', true]])
    const marks = marksOf({ citations, key_citation: null } as unknown as QaAnswer, docs)
    expect(marks.map((m) => [m.n, m.doc, m.unit])).toEqual([[1, 'hist:H07/H07-QA/1.0', 'H-1'], [2, 'hist:H07/H07-QA/1.0', 'H-2'], [3, 'hist:/QP-07/3', 'X']])
    expect(tripleOf(docs, marks[0], '성적서는 출하 전에 냈다.')).toEqual({ before: '초도품은 전 치수를 측정했다.', quote: '성적서는 출하 전에 냈다.', after: '항목: 시편 · 수량: 5개' })
  })

  it("prefers the server's own neighbours of a quote", () => {
    const citation = {
      contexts: [{ quote: '기한은 10월 15일이다.', neighbours: [
        { text: '다만 도면 개정 시 다시 정한다.', place: 'L14', before: false, needed: true },
        { text: '회신 기한을 알린다.', place: 'L12', before: true, needed: false },
      ] }],
    } as Pick<QaCitation, 'contexts'>
    expect(contextOf(citation, '기한은 10월 15일이다.')).toEqual({ before: '회신 기한을 알린다.', quote: '기한은 10월 15일이다.', after: '다만 도면 개정 시 다시 정한다.' })
    expect(contextOf(citation, '다른 문장')).toBeNull()
    expect(contextOf({}, '기한은 10월 15일이다.')).toBeNull()
  })

  it('steps through the citations and wraps around', () => {
    const marks = [mark('a', [], 1), mark('b', [], 3)]
    expect([stepMark(marks, null, 1), stepMark(marks, 1, 1), stepMark(marks, 3, 1), stepMark(marks, 1, -1), stepMark(marks, null, -1)]).toEqual([1, 3, 1, 3, 3])
    expect(stepMark([], 1, 1)).toBeNull()
  })
})
