// The past work history as a list one can search, filter and open (meeting of 11/30): the RFQs finished here, and the
// past cases and company documents registered in the history index (GET /api/v1/history/records). Words typed into the
// search box are looked up in the records' own fields and, through the search API (no model call), inside the documents.
import type { HistoryCase, HistoryCompanyDocument, Intake, QaChunk, WorkflowSummary } from '../api/types'
import type { Mark } from './evidence'

export type RecordKind = 'rfq' | 'case' | 'document'

export const RECORD_LABEL: Record<RecordKind, string> = { rfq: '끝난 RFQ', case: '과거 사례', document: '사내 문서' }

export interface HistoryRecord {
  /** Stable key for the address bar: rfq:<intake> · case:<case> · doc:<document>/<revision>. */
  open: string
  kind: RecordKind
  title: string
  /** What the record is about, under its title: a case's topics, a document's number and revision. */
  detail: string
  customer: string
  /** Part numbers with their revision, e.g. 「B-EM110 A」. */
  parts: string[]
  departments: string[]
  /** ISO date or time, empty when the record has none. */
  at: string
  files: string[]
  /** Text of a piece the search found inside the record's documents. */
  snippet: string
  intakeId: string
}

/** RFQs with a final approval are past history from then on. */
export function closedRecords(intakes: Intake[], workflows: WorkflowSummary[]): HistoryRecord[] {
  const closed = new Set(workflows.filter((w) => w.closed).map((w) => w.intake_id))
  return intakes
    .filter((intake) => closed.has(intake.id))
    .map((intake) => ({
      open: `rfq:${intake.id}`,
      kind: 'rfq' as const,
      title: intake.customer_request_id ?? `접수 ${intake.id.slice(0, 8)}`,
      detail: '',
      customer: intake.customer ?? '',
      parts: [],
      departments: [],
      at: intake.received_at,
      files: intake.documents.map((d) => d.filename),
      snippet: '',
      intakeId: intake.id,
    }))
}

/** The customer of a past case as the screens name it: the request number carries only the code (REQ-B-… → 고객 B). */
export const customerName = (code: string): string => (code ? `고객 ${code}` : '')

export const partName = (part: { part: string; revision: string }): string => [part.part, part.revision].filter(Boolean).join(' ')

/** Registered past cases, the latest first. */
export function caseRecords(cases: HistoryCase[]): HistoryRecord[] {
  return cases
    .map((c) => ({
      open: `case:${c.case_id}`,
      kind: 'case' as const,
      title: [c.case_id, c.request].filter(Boolean).join(' · '),
      detail: c.topics.join(' · '),
      customer: customerName(c.customer),
      parts: c.parts.map(partName),
      departments: c.departments,
      at: c.received_on || c.period_from,
      files: c.documents.map((d) => d.title),
      snippet: '',
      intakeId: '',
    }))
    .sort((a, b) => b.at.localeCompare(a.at) || a.title.localeCompare(b.title))
}

const PART = /(?<![A-Za-z0-9-])[A-Z]{1,3}-[A-Z]{2}\d{3}(?![A-Za-z0-9])/g

/** Registered company documents (standards, ledgers), in the order the API gives them (latest first). */
export function documentRecords(documents: HistoryCompanyDocument[]): HistoryRecord[] {
  return documents.map((d) => ({
    open: `doc:${d.doc_id}/${d.revision}`,
    kind: 'document' as const,
    title: d.title || d.doc_id,
    detail: [d.doc_id, d.revision && `개정 ${d.revision}`].filter(Boolean).join(' · '),
    customer: '',
    // A standard written for one item names it as its target.
    parts: [...new Set(d.target.match(PART) ?? [])],
    departments: d.department ? [d.department] : [],
    at: d.date,
    files: [d.doc_id],
    snippet: '',
    intakeId: '',
  }))
}

/** What an opened record is: an RFQ, a past case, or a document with its revision. */
export function parseOpen(open: string): { kind: RecordKind; id: string; revision: string } | null {
  if (open.startsWith('rfq:')) return { kind: 'rfq', id: open.slice(4), revision: '' }
  if (open.startsWith('case:')) return { kind: 'case', id: open.slice(5), revision: '' }
  if (!open.startsWith('doc:')) return null
  const rest = open.slice(4)
  const cut = rest.lastIndexOf('/')
  return cut < 0 ? { kind: 'document', id: rest, revision: '' } : { kind: 'document', id: rest.slice(0, cut), revision: rest.slice(cut + 1) }
}

/** A past document's record: its case when it belongs to one, else the document itself. */
export const openOf = (doc: { caseId: string; key: string }): string =>
  doc.caseId ? `case:${doc.caseId}` : `doc:${doc.key.slice('hist:/'.length)}`

/** The key evidence.ts gives a past document, so marks can point at it. */
const docKey = (c: { case_id: string; doc_id: string; revision: string }) => `hist:${c.case_id}/${c.doc_id}/${c.revision}`

export interface Hit {
  /** The first piece found, to show under the record's title. */
  snippet: string
  /** The pieces the search found, as marks on the record's documents. */
  marks: Mark[]
}

/** What a search found inside the documents, by record: the case of a piece, or its company document. */
export function hitsOf(chunks: QaChunk[]): Map<string, Hit> {
  const hits = new Map<string, Hit>()
  for (const chunk of chunks.filter((c) => (c.origin ?? 'history') === 'history')) {
    const members = chunk.members?.length ? chunk.members : [{ ...chunk, chunk_id: '', document_id: '' }]
    for (const m of members) {
      const open = m.case_id ? `case:${m.case_id}` : `doc:${m.doc_id}/${m.revision}`
      const hit = hits.get(open) ?? { snippet: m.text, marks: [] }
      if (!hit.marks.some((mark) => mark.unit === m.evidence_id))
        hit.marks.push({ n: hit.marks.length + 1, doc: docKey(m), unit: m.evidence_id, quotes: [m.text], key: false })
      hits.set(open, hit)
    }
  }
  return hits
}

const tokens = (words: string) => words.toLowerCase().split(/\s+/).filter(Boolean)

/** Records whose own fields (title, customer, parts, departments, file names) hold every word. */
export const matchRecords = (records: HistoryRecord[], words: string): HistoryRecord[] => {
  const needles = tokens(words)
  return records.filter((r) => {
    const text = [r.title, r.detail, r.customer, ...r.parts, ...r.departments, ...r.files].join(' ').toLowerCase()
    return needles.every((word) => text.includes(word))
  })
}

/**
 * The list for the words typed: without words every record; with words the records the search found inside their
 * documents (in the search's order, with the piece found) and then the ones whose own fields hold the words.
 */
export function searchRecords(records: HistoryRecord[], words: string, hits: Map<string, Hit>): HistoryRecord[] {
  if (!tokens(words).length) return records
  const byOpen = new Map(records.map((r) => [r.open, r]))
  const found = [...hits].flatMap(([open, hit]) => {
    const record = byOpen.get(open)
    return record ? [{ ...record, snippet: hit.snippet }] : []
  })
  const seen = new Set(found.map((r) => r.open))
  return [...found, ...matchRecords(records, words).filter((r) => !seen.has(r.open))]
}

export interface HistoryFilter {
  kind: '' | RecordKind
  customer: string
  year: string
  part: string
  department: string
}

export const NO_FILTER: HistoryFilter = { kind: '', customer: '', year: '', part: '', department: '' }

export const yearOf = (record: HistoryRecord): string => record.at.slice(0, 4)

/** A part number without its revision, so 「B-EM110 A」 and 「B-EM110 B」 are one part. */
export const partOf = (name: string): string => name.split(' ')[0]

export const filterRecords = (records: HistoryRecord[], f: HistoryFilter): HistoryRecord[] =>
  records.filter(
    (r) =>
      (!f.kind || r.kind === f.kind) &&
      (!f.customer || r.customer === f.customer) &&
      (!f.year || yearOf(r) === f.year) &&
      (!f.part || r.parts.some((p) => partOf(p) === f.part)) &&
      (!f.department || r.departments.includes(f.department)),
  )

/** The values the filter boxes offer, from every record: customers and parts by name, years latest first. */
export function filterChoices(records: HistoryRecord[]): { customers: string[]; years: string[]; parts: string[]; departments: string[] } {
  const sorted = (values: string[]) => [...new Set(values.filter(Boolean))].sort((a, b) => a.localeCompare(b, 'ko'))
  return {
    customers: sorted(records.map((r) => r.customer)),
    years: sorted(records.map(yearOf)).reverse(),
    parts: sorted(records.flatMap((r) => r.parts.map(partOf))),
    departments: sorted(records.flatMap((r) => r.departments)),
  }
}

export type HistoryGroup = 'none' | 'customer' | 'year' | 'part'

const UNKNOWN: Record<Exclude<HistoryGroup, 'none'>, string> = {
  customer: '고객 정보 없음',
  year: '시기 정보 없음',
  part: '부품 정보 없음',
}

/** Records grouped for reading; a record with several parts stands under each, the ones without a value come last. */
export function groupRecords(records: HistoryRecord[], by: HistoryGroup): { label: string; items: HistoryRecord[] }[] {
  if (by === 'none') return records.length ? [{ label: '', items: records }] : []
  const groups = new Map<string, HistoryRecord[]>()
  for (const record of records) {
    const values = by === 'customer' ? [record.customer] : by === 'year' ? [yearOf(record)] : [...new Set(record.parts.map(partOf))]
    for (const value of values.length ? values : ['']) groups.set(value, [...(groups.get(value) ?? []), record])
  }
  return [...groups]
    .sort(([a], [b]) => (!a ? 1 : !b ? -1 : by === 'year' ? b.localeCompare(a) : a.localeCompare(b, 'ko')))
    .map(([value, items]) => ({ label: value ? (by === 'year' ? `${value}년` : value) : UNKNOWN[by], items }))
}

/** The address of a record; the words are kept so the pieces they found stay marked in the opened documents. */
export function historyLink(open: string, words?: string): string {
  const params = new URLSearchParams()
  if (words) params.set('q', words)
  if (open) params.set('open', open)
  const text = params.toString()
  return `/history${text ? `?${text}` : ''}`
}

/** A record kept open as a tab above the opened one. */
export interface OpenTab {
  open: string
  title: string
  words: string
}

export const MAX_TABS = 8

/** The opened record goes to the end once; the oldest tab goes when there are too many. */
export const withTab = (tabs: OpenTab[], tab: OpenTab): OpenTab[] =>
  tabs.some((t) => t.open === tab.open) ? tabs : [...tabs, tab].slice(-MAX_TABS)

/** A long text cut around the first word found, split so the words can be marked. */
export function snippetOf(text: string, words: string, size = 120): { text: string; hit: boolean }[] {
  const flat = text.replace(/\s+/g, ' ').trim()
  const needles = tokens(words)
  const at = Math.max(0, Math.min(...needles.map((w) => flat.toLowerCase().indexOf(w)).filter((i) => i >= 0), flat.length))
  const from = at === flat.length || at < size / 3 ? 0 : at - Math.floor(size / 3)
  const cut = (from ? '…' : '') + flat.slice(from, from + size) + (from + size < flat.length ? '…' : '')
  if (!needles.length) return [{ text: cut, hit: false }]
  const pattern = new RegExp(`(${needles.map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|')})`, 'gi')
  return cut
    .split(pattern)
    .filter(Boolean)
    .map((part) => ({ text: part, hit: needles.includes(part.toLowerCase()) }))
}
