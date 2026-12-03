// What the original-document pane shows: documents as file tabs, their text in reading order, the cited sentence
// highlighted, and one sentence before and after it in a lighter tone (meeting of 11/30).
import type { HistoryDocument, IntakeChunks, QaAnswer, QaChunk, QaCitation, QaOrigin, SourceOrigin } from '../api/types'
import { originOf } from './qa'
import { originLabel } from './workflow'

/** One piece of the original text. */
export interface Unit {
  id: string
  text: string
  place: string
  table: boolean
}

/** A page, a sheet or a section: the pieces shown on one sheet of paper. */
export interface Leaf {
  label: string
  units: Unit[]
}

export interface SourceDoc {
  key: string
  origin: QaOrigin
  name: string
  detail: string
  format: string
  leaves: Leaf[]
  /** True when only the pieces the search found are known, not the whole document. */
  partial: boolean
  caseId: string
}

/** A citation put on the original: which document and piece it is in, and the sentences to mark. */
export interface Mark {
  n: number
  doc: string
  unit: string
  quotes: string[]
  key: boolean
}

export interface Triple {
  before: string
  quote: string
  after: string
}

const squash = (text: string) => text.replace(/\s+/g, ' ').trim()

// A sentence ends at 다./요./오. or at . ! ? before a space (not after a digit: 「주기 3. 장착면」), or at a line break.
const SENTENCE_END = /[다요오]\.(?=\s|$)|(?<![\d\s])[.!?](?=\s|$)|\n/g

/** The text cut into sentences, each with its position. */
export function sentences(text: string): { start: number; end: number; text: string }[] {
  const out: { start: number; end: number; text: string }[] = []
  let from = 0
  const push = (end: number) => {
    const raw = text.slice(from, end)
    const lead = raw.length - raw.trimStart().length
    const body = raw.trim()
    if (body) out.push({ start: from + lead, end: from + lead + body.length, text: body })
    from = end
  }
  for (const match of text.matchAll(SENTENCE_END)) push(match.index + match[0].length)
  push(text.length)
  return out
}

/** Where a quote sits in a text, tolerating different white space; null when it is not there. */
export function findQuote(text: string, quote: string): { start: number; end: number } | null {
  const exact = text.indexOf(quote)
  if (exact >= 0 && quote) return { start: exact, end: exact + quote.length }
  const words = squash(quote).split(' ').filter(Boolean)
  if (!words.length) return null
  const pattern = words.map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('\\s+')
  const match = new RegExp(pattern).exec(text)
  return match ? { start: match.index, end: match.index + match[0].length } : null
}

export type PieceKind = 'plain' | 'quote' | 'near'
export interface Piece {
  kind: PieceKind
  text: string
  n: number[]
}

/** The neighbours of one citation that fall into other pieces of the same page. */
interface Edge {
  unit: string
  side: 'first' | 'last'
  n: number
}

/**
 * The text of each piece of a page cut into plain, quoted and neighbouring parts. A neighbour is the sentence right
 * before or after the quote; at the edge of a piece it is the adjacent sentence of the next piece of the same page.
 * Quotes win over neighbours.
 */
export function markLeaf(leaf: Leaf, marks: Mark[]): Map<string, Piece[]> {
  const mine = new Map<string, Mark[]>()
  for (const mark of marks) mine.set(mark.unit, [...(mine.get(mark.unit) ?? []), mark])
  const spans = new Map<string, { start: number; end: number; kind: PieceKind; n: number }[]>()
  const add = (unit: string, span: { start: number; end: number; kind: PieceKind; n: number }) =>
    spans.set(unit, [...(spans.get(unit) ?? []), span])
  const edges: Edge[] = []

  leaf.units.forEach((unit, at) => {
    const list = sentences(unit.text)
    for (const mark of mine.get(unit.id) ?? [])
      for (const quote of mark.quotes) {
        const hit = findQuote(unit.text, quote)
        if (!hit) continue
        // The whole sentence is the evidence, also when the quote is a part of it.
        const inside = list.filter((s) => s.start < hit.end && s.end > hit.start)
        const start = inside.length ? Math.min(hit.start, inside[0].start) : hit.start
        const end = inside.length ? Math.max(hit.end, inside[inside.length - 1].end) : hit.end
        add(unit.id, { start, end, kind: 'quote', n: mark.n })
        const before = list.filter((s) => s.end <= start).at(-1)
        const after = list.find((s) => s.start >= end)
        if (before) add(unit.id, { start: before.start, end: before.end, kind: 'near', n: mark.n })
        else if (leaf.units[at - 1]) edges.push({ unit: leaf.units[at - 1].id, side: 'last', n: mark.n })
        if (after) add(unit.id, { start: after.start, end: after.end, kind: 'near', n: mark.n })
        else if (leaf.units[at + 1]) edges.push({ unit: leaf.units[at + 1].id, side: 'first', n: mark.n })
      }
  })
  for (const edge of edges) {
    const unit = leaf.units.find((u) => u.id === edge.unit)
    const list = unit ? sentences(unit.text) : []
    const target = edge.side === 'first' ? list[0] : list.at(-1)
    if (target) add(edge.unit, { start: target.start, end: target.end, kind: 'near', n: edge.n })
  }

  const out = new Map<string, Piece[]>()
  for (const unit of leaf.units) {
    const own = spans.get(unit.id) ?? []
    const quotes = own.filter((s) => s.kind === 'quote')
    const near = own.filter((s) => s.kind === 'near' && !quotes.some((q) => q.start < s.end && q.end > s.start))
    const ordered = [...quotes, ...near].sort((a, b) => a.start - b.start || a.end - b.end)
    const merged: { start: number; end: number; kind: PieceKind; n: number[] }[] = []
    for (const span of ordered) {
      const last = merged.at(-1)
      if (last && span.start < last.end) {
        if (last.kind === span.kind) last.end = Math.max(last.end, span.end)
        if (last.kind === span.kind && !last.n.includes(span.n)) last.n.push(span.n)
      } else merged.push({ start: span.start, end: span.end, kind: span.kind, n: [span.n] })
    }
    const pieces: Piece[] = []
    let at = 0
    for (const span of merged) {
      if (span.start > at) pieces.push({ kind: 'plain', text: unit.text.slice(at, span.start), n: [] })
      pieces.push({ kind: span.kind, text: unit.text.slice(span.start, span.end), n: span.n })
      at = span.end
    }
    if (at < unit.text.length) pieces.push({ kind: 'plain', text: unit.text.slice(at), n: [] })
    out.set(unit.id, pieces)
  }
  return out
}

/** The quote with one sentence before and after it, for the evidence list under an answer. */
export function tripleOf(docs: SourceDoc[], mark: Mark | undefined, quote: string): Triple {
  const doc = docs.find((d) => d.key === mark?.doc)
  const leaf = doc?.leaves.find((l) => l.units.some((u) => u.id === mark?.unit))
  if (!mark || !leaf) return { before: '', quote, after: '' }
  const pieces = markLeaf(leaf, [{ ...mark, quotes: [quote] }])
  const flat = leaf.units.flatMap((u) => pieces.get(u.id) ?? [])
  const at = flat.findIndex((p) => p.kind === 'quote')
  if (at < 0) return { before: '', quote, after: '' }
  const near = (list: Piece[]) => squash(list.find((p) => p.kind === 'near')?.text ?? '')
  return { before: near([...flat.slice(0, at)].reverse()), quote: squash(flat[at].text), after: near(flat.slice(at + 1)) }
}

/**
 * The neighbours the server chose for a quote (the sentence before and after it in the same paragraph, or the
 * adjacent table rows), as one triple; null when the answer carries none for this quote.
 */
export function contextOf(citation: Pick<QaCitation, 'contexts'>, quote: string): Triple | null {
  const neighbours = citation.contexts?.find((entry) => entry.quote === quote)?.neighbours
  if (!neighbours?.length) return null
  const side = (before: boolean) => squash(neighbours.filter((row) => row.before === before).map((row) => row.text).join(' '))
  return { before: side(true), quote: squash(quote), after: side(false) }
}

// ── Documents

const leafOf = (origins: SourceOrigin[], section: string[]): string => {
  const first = origins[0]
  if (first?.kind === 'page') return `${first.page}쪽`
  if (first?.kind === 'cells') return `시트 ${first.sheet}`
  if (first?.kind === 'svg_node') return '도면 글'
  return section.filter(Boolean).at(0) ?? '본문'
}

/** The current RFQ's documents from the chunk API, in upload order. */
export function rfqDocs(data: IntakeChunks | null | undefined): SourceDoc[] {
  if (!data) return []
  return data.documents.map((doc) => {
    const leaves: Leaf[] = []
    for (const item of data.chunks.filter((c) => c.document_id === doc.document_id)) {
      const label = leafOf(item.origins, item.chunk.section)
      // Keep reading order: a page that comes back later starts a new sheet.
      if (leaves.at(-1)?.label !== label) leaves.push({ label, units: [] })
      leaves.at(-1)!.units.push({
        id: item.chunk.chunk_id,
        text: item.chunk.text,
        place: item.origins.map(originLabel).join(', '),
        table: item.chunk.kind === 'table_row',
      })
    }
    return {
      key: `rfq:${doc.document_id}`,
      origin: 'current_rfq' as const,
      name: doc.filename,
      detail: doc.status === 'processed' ? doc.title : doc.detail || doc.reason || '읽지 못한 파일',
      format: doc.file_format,
      leaves,
      partial: false,
      caseId: '',
    }
  })
}

export const historyKey = (c: { case_id: string; doc_id: string; revision: string }) => `hist:${c.case_id}/${c.doc_id}/${c.revision}`

/**
 * A registered past document with its whole text (GET /api/v1/history/…), one sheet per section. A piece keeps its
 * evidence ID, so a chatbot citation finds its sentence here. `inCase` leaves the case number out of the tab name.
 */
export function historyDoc(document: HistoryDocument, inCase = false): SourceDoc {
  const leaves: Leaf[] = []
  for (const piece of document.texts) {
    const label = piece.section || '본문'
    if (leaves.at(-1)?.label !== label) leaves.push({ label, units: [] })
    leaves.at(-1)!.units.push({ id: piece.evidence_id, text: piece.text, place: piece.place, table: piece.piece === 'table_row' })
  }
  return {
    key: historyKey(document),
    origin: 'history',
    name: [!inCase && document.case_id, document.title || document.doc_id].filter(Boolean).join(' · '),
    detail: [document.kind_label, document.doc_id, document.revision && `개정 ${document.revision}`, document.department, document.date]
      .filter(Boolean)
      .join(' · '),
    format: document.kind,
    leaves,
    partial: false,
    caseId: document.case_id,
  }
}

/** The past documents an answer cites: one reference per document, to fetch its whole text. */
export function citedHistory(citations: QaCitation[]): { case_id: string; doc_id: string; revision: string }[] {
  const refs = new Map<string, { case_id: string; doc_id: string; revision: string }>()
  for (const c of citations.filter((x) => originOf(x) === 'history' && x.doc_id))
    refs.set(historyKey(c), { case_id: c.case_id, doc_id: c.doc_id, revision: c.revision })
  return [...refs.values()]
}

/** Whole documents first; a document that could not be fetched stays as the pieces the search found. */
export const preferWhole = (whole: SourceDoc[], pieced: SourceDoc[]): SourceDoc[] => [
  ...whole,
  ...pieced.filter((p) => !whole.some((w) => w.key === p.key)),
]

/** Past-history documents pieced together from what a search found — used when the whole document cannot be read. */
export function historyDocs(chunks: QaChunk[], citations: QaCitation[] = []): SourceDoc[] {
  const docs = new Map<string, SourceDoc>()
  const open = (c: { case_id: string; doc_id: string; revision: string; title: string; kind: string; kind_label: string }) => {
    const key = historyKey(c)
    if (!docs.has(key))
      docs.set(key, {
        key,
        origin: 'history',
        name: [c.case_id, c.title || c.doc_id].filter(Boolean).join(' · '),
        detail: [c.kind_label, c.revision && `개정 ${c.revision}`].filter(Boolean).join(' · '),
        format: c.kind,
        leaves: [{ label: '찾은 조각', units: [] }],
        partial: true,
        caseId: c.case_id,
      })
    return docs.get(key)!
  }
  const put = (doc: SourceDoc, unit: Unit) => {
    if (!doc.leaves[0].units.some((u) => u.id === unit.id || squash(u.text) === squash(unit.text))) doc.leaves[0].units.push(unit)
  }
  for (const chunk of chunks.filter((c) => (c.origin ?? 'history') === 'history')) {
    const doc = open(chunk)
    const members = chunk.members?.length ? chunk.members : [{ ...chunk, chunk_id: '', document_id: '' }]
    for (const m of members) put(doc, { id: m.evidence_id, text: m.text, place: m.place, table: false })
  }
  for (const c of citations.filter((x) => originOf(x) === 'history')) {
    const doc = open(c)
    const known = doc.leaves[0].units.some((u) => c.quotes.some((q) => findQuote(u.text, q)))
    if (!known) put(doc, { id: c.evidence_id, text: c.quotes.join('\n'), place: c.place, table: false })
  }
  return [...docs.values()]
}

/** Put the citations of an answer on the documents. A citation whose place is unknown is left out. */
export function marksOf(result: Pick<QaAnswer, 'citations' | 'key_citation'>, docs: SourceDoc[]): Mark[] {
  return result.citations.flatMap((c) => {
    const key = result.key_citation?.n === c.n
    if (originOf(c) === 'current_rfq') {
      const doc = docs.find((d) => d.key === `rfq:${c.document_id}`)
      const unit = doc?.leaves.flatMap((l) => l.units).find((u) => u.id === c.chunk_id)
      return doc && unit ? [{ n: c.n, doc: doc.key, unit: unit.id, quotes: c.quotes, key }] : []
    }
    const doc = docs.find((d) => d.key === historyKey(c))
    const units = doc?.leaves.flatMap((l) => l.units) ?? []
    const unit = units.find((u) => u.id === c.evidence_id && c.quotes.some((q) => findQuote(u.text, q))) ?? units.find((u) => c.quotes.some((q) => findQuote(u.text, q)))
    return doc && unit ? [{ n: c.n, doc: doc.key, unit: unit.id, quotes: c.quotes, key }] : []
  })
}

/** The next citation in either direction, wrapping around; null when the answer has none. */
export function stepMark(marks: Mark[], current: number | null, by: 1 | -1): number | null {
  if (!marks.length) return null
  const at = marks.findIndex((m) => m.n === current)
  if (at < 0) return (by > 0 ? marks[0] : marks[marks.length - 1]).n
  return marks[(at + by + marks.length) % marks.length].n
}
