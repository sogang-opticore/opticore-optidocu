import { useEffect, useRef, type KeyboardEvent, type ReactNode } from 'react'
import { markLeaf, stepMark, type Mark, type Piece, type SourceDoc } from '../lib/evidence'
import { ORIGIN_LABEL } from '../lib/qa'
import { Icon, type IconName } from './Icon'

const FORMAT_ICON: Record<string, IconName> = { email: 'mail', xlsx: 'sheet', svg: 'draw' }

function PieceText({ piece, origin, active, onMark }: { piece: Piece; origin: string; active: number | null; onMark: (n: number) => void }) {
  if (piece.kind === 'plain') return <>{piece.text}</>
  const on = active !== null && piece.n.includes(active)
  if (piece.kind === 'near') return <span className={`near near-${origin}${on ? ' on' : ''}`}>{piece.text}</span>
  return (
    <mark className={`hl hl-${origin}${on ? ' on' : ''}`} data-n={piece.n.join(' ')} onClick={() => onMark(piece.n[0])}>
      {piece.text}
      <sup>{piece.n.join(' · ')}</sup>
    </mark>
  )
}

/**
 * The original documents: one tab per file, the text of the chosen file on sheets of paper, the cited sentences
 * highlighted with one sentence before and after them in a lighter tone.
 */
export function DocViewer({
  docs,
  marks,
  active,
  docKey,
  onDoc,
  onMark,
  empty,
  actions,
  tag,
  noun = { step: '근거', mark: '근거 문장' },
}: {
  docs: SourceDoc[]
  marks: Mark[]
  active: number | null
  docKey: string
  onDoc: (key: string) => void
  onMark: (n: number) => void
  empty: ReactNode
  actions?: (doc: SourceDoc) => ReactNode
  /** What the documents are called when the screen is not about the current RFQ. */
  tag?: string
  /** What a mark is called: evidence of an answer (default), or a piece a search found. */
  noun?: { step: string; mark: string }
}) {
  const doc = docs.find((d) => d.key === docKey) ?? docs[0]
  const body = useRef<HTMLDivElement>(null)
  const tabs = useRef<HTMLDivElement>(null)
  const current = doc?.key

  // Bring the chosen evidence into view, or start at the top of another file.
  useEffect(() => {
    const box = body.current
    if (!box) return
    const target = active !== null ? box.querySelector<HTMLElement>(`mark[data-n~="${active}"]`) : null
    const top = target ? target.getBoundingClientRect().top - box.getBoundingClientRect().top + box.scrollTop - box.clientHeight * 0.32 : 0
    box.scrollTo({ top, behavior: target ? 'smooth' : 'auto' })
    const strip = tabs.current
    const tab = strip?.querySelector<HTMLElement>('[aria-selected="true"]')
    if (strip && tab) strip.scrollTo({ left: tab.offsetLeft - (strip.clientWidth - tab.offsetWidth) / 2, behavior: 'smooth' })
  }, [active, current])

  if (!doc) return <div className="dv dv-empty">{empty}</div>

  function onKey(event: KeyboardEvent) {
    const step = event.key === 'ArrowRight' ? 1 : event.key === 'ArrowLeft' ? -1 : 0
    if (!step) return
    event.preventDefault()
    const at = docs.indexOf(doc!)
    onDoc(docs[(at + step + docs.length) % docs.length].key)
    requestAnimationFrame(() => tabs.current?.querySelector<HTMLElement>('[aria-selected="true"]')?.focus())
  }

  const own = marks.filter((m) => m.doc === doc.key)
  const at = marks.findIndex((m) => m.n === active)
  return (
    <div className="dv">
      <div className="dv-tabs" role="tablist" aria-label="원문 파일" ref={tabs} onKeyDown={onKey}>
        {docs.map((d) => {
          const count = marks.filter((m) => m.doc === d.key).length
          return (
            <button
              key={d.key}
              type="button"
              role="tab"
              aria-selected={d.key === doc.key}
              tabIndex={d.key === doc.key ? 0 : -1}
              className={`dv-tab tab-${d.origin}`}
              title={`${tag ?? ORIGIN_LABEL[d.origin]} · ${d.name}`}
              onClick={() => onDoc(d.key)}
            >
              <Icon name={FORMAT_ICON[d.format] ?? 'doc'} />
              <span>{d.name}</span>
              {count > 0 && <b>{count}</b>}
            </button>
          )
        })}
      </div>
      <div className="dv-bar">
        <span className={`origin-tag origin-${doc.origin}`}>{tag ?? ORIGIN_LABEL[doc.origin]}</span>
        <span className="dv-name">{doc.detail || doc.name}</span>
        {marks.length > 0 && (
          <span className="dv-step" role="group" aria-label={`${noun.step} 이동`}>
            <button type="button" aria-label={`앞 ${noun.step}`} onClick={() => onMark(stepMark(marks, active, -1)!)}>
              <Icon name="prev" />
            </button>
            <span>
              {noun.step} {at < 0 ? '–' : at + 1} / {marks.length}
            </span>
            <button type="button" aria-label={`다음 ${noun.step}`} onClick={() => onMark(stepMark(marks, active, 1)!)}>
              <Icon name="next" />
            </button>
          </span>
        )}
        {actions?.(doc)}
      </div>
      <div className="dv-body" ref={body} tabIndex={0} role="tabpanel" aria-label={doc.name}>
        {doc.partial && (
          <p className="slot-note">이 문서의 원문 전체를 읽지 못해, 검색이 찾은 조각만 보입니다.</p>
        )}
        {doc.leaves.length === 0 && <p className="dv-none">{doc.detail || '글자를 읽을 수 없는 파일입니다.'}</p>}
        {doc.leaves.map((leaf, i) => {
          const pieces = markLeaf(leaf, own)
          return (
            <section key={i} className="dv-leaf" aria-label={leaf.label}>
              <span className="dv-leaf-label">{leaf.label}</span>
              {leaf.units.map((unit) => (
                <p key={unit.id} className={unit.table ? 'dv-row' : undefined} title={unit.place || undefined}>
                  {(pieces.get(unit.id) ?? []).map((piece, j) => (
                    <PieceText key={j} piece={piece} origin={doc.origin} active={active} onMark={onMark} />
                  ))}
                </p>
              ))}
            </section>
          )
        })}
      </div>
      {own.length > 0 && (
        <p className="dv-legend">
          <span className={`hl hl-${doc.origin}`}>{noun.mark}</span>
          <span className={`near near-${doc.origin}`}>앞뒤 한 문장</span>
        </p>
      )}
    </div>
  )
}
