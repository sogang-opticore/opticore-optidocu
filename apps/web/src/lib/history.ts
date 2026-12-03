// The past work history as a list one can search, filter and open (meeting of 11/30): the RFQs finished here, and what
// a search found among the registered past cases and company documents. There is no API for the whole list yet.
import type { Intake, QaChunk, WorkflowSummary } from '../api/types'
import { historyDocs, type SourceDoc } from './evidence'

export type RecordKind = 'rfq' | 'case' | 'document'

export const RECORD_LABEL: Record<RecordKind, string> = { rfq: '끝난 RFQ', case: '과거 사례', document: '사내 문서' }

export interface HistoryRecord {
  /** Stable key for the address bar: rfq:<intake> · case:<case> · doc:<document>. */
  open: string
  kind: RecordKind
  title: string
  customer: string
  /** ISO time, empty when the API does not give one. */
  at: string
  files: string[]
  snippet: string
  docs: SourceDoc[]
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
      customer: intake.customer ?? '',
      at: intake.received_at,
      files: intake.documents.map((d) => d.filename),
      snippet: '',
      docs: [],
      intakeId: intake.id,
    }))
}

/** A past document's record: its case when it belongs to one, else the document itself. */
export const openOf = (doc: Pick<SourceDoc, 'caseId' | 'key'>): string =>
  doc.caseId ? `case:${doc.caseId}` : `doc:${doc.key.slice('hist:/'.length)}`

/** Search results put together by past case, or by document when it is a company document. */
export function foundRecords(chunks: QaChunk[]): HistoryRecord[] {
  const records = new Map<string, HistoryRecord>()
  for (const doc of historyDocs(chunks)) {
    const open = openOf(doc)
    const record = records.get(open) ?? {
      open,
      kind: doc.caseId ? ('case' as const) : ('document' as const),
      title: doc.caseId || doc.name,
      customer: '',
      at: '',
      files: [],
      snippet: doc.leaves[0]?.units[0]?.text ?? '',
      docs: [],
      intakeId: '',
    }
    record.files.push(doc.caseId ? doc.name.split(' · ').slice(1).join(' · ') : doc.name)
    record.docs.push(doc)
    records.set(open, record)
  }
  return [...records.values()]
}

const tokens = (words: string) => words.toLowerCase().split(/\s+/).filter(Boolean)

/** Finished RFQs whose customer, request number or file names hold every word. */
export const matchRecords = (records: HistoryRecord[], words: string): HistoryRecord[] => {
  const needles = tokens(words)
  return records.filter((r) => {
    const text = [r.title, r.customer, ...r.files].join(' ').toLowerCase()
    return needles.every((word) => text.includes(word))
  })
}

export interface HistoryFilter {
  kind: '' | RecordKind
  customer: string
  year: string
}

export const yearOf = (record: HistoryRecord): string => record.at.slice(0, 4)

export const filterRecords = (records: HistoryRecord[], f: HistoryFilter): HistoryRecord[] =>
  records.filter(
    (r) => (!f.kind || r.kind === f.kind) && (!f.customer || r.customer === f.customer) && (!f.year || yearOf(r) === f.year),
  )

export type HistoryGroup = 'none' | 'customer' | 'year'

/** Records grouped for reading; the ones whose value is unknown come last. */
export function groupRecords(records: HistoryRecord[], by: HistoryGroup): { label: string; items: HistoryRecord[] }[] {
  if (by === 'none') return records.length ? [{ label: '', items: records }] : []
  const groups = new Map<string, HistoryRecord[]>()
  for (const record of records) {
    const value = by === 'customer' ? record.customer : yearOf(record)
    groups.set(value, [...(groups.get(value) ?? []), record])
  }
  return [...groups]
    .sort(([a], [b]) => (!a ? 1 : !b ? -1 : by === 'year' ? b.localeCompare(a) : a.localeCompare(b, 'ko')))
    .map(([value, items]) => ({ label: value ? (by === 'year' ? `${value}년` : value) : by === 'year' ? '시기 정보 없음' : '고객 정보 없음', items }))
}

/** The address of a record; the words are kept because search results are found again with them. */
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
