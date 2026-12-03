import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { askQuestion, downloadDocument, getHistoryDocument, getIntakeChunks, getQaModel, listIntakes, listWorkflows, type Question } from '../api/endpoints'
import type { QaAnswer, QaChunk, QaModel, QaScope } from '../api/types'
import { DocViewer } from '../components/DocViewer'
import { ErrorBox } from '../components/ErrorBox'
import { Icon } from '../components/Icon'
import { contextFrom } from '../lib/chatbot'
import { saveBlob } from '../lib/download'
import { citedHistory, contextOf, historyDoc, historyDocs, marksOf, preferWhole, rfqDocs, tripleOf, type Mark, type SourceDoc } from '../lib/evidence'
import { formatDateTime } from '../lib/format'
import { historyLink, openOf } from '../lib/history'
import { answerMeta, citationGroups, ORIGIN_LABEL, originOf, QA_SCOPE, qaStatus, rfqChoices, SCOPE_ORDER, scopeFor, searchSummary } from '../lib/qa'
import { useLoad } from '../lib/useLoad'
import { useMe } from '../sessionContext'

// 챗봇 — B 파이프라인 · 문서 · 이력 질의응답 (WBS 1.2 · 화면 1.3.2)
// 답은 근거 문장 번호로만 만들고, 인용은 원문 문장 그대로다. 근거가 없으면 지어내지 않고 그렇다고 알린다.
// 왼쪽은 원문(파일 탭 · 근거 문장 강조 · 앞뒤 한 문장은 옅게), 오른쪽은 대화다(11/30 회의 — 시안 10 구조 · 시안 01 색).
// 어디에서 찾을지는 셋 가운데 하나로 고른다(현재 RFQ · 둘 다 · 과거 업무 이력).

interface Asked {
  key: number
  request: Question
  result: QaAnswer
}

function Elapsed({ since }: { since: number }) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(timer)
  }, [])
  return <span>{Math.max(0, Math.round((now - since) / 1000))}초</span>
}

/** Search details for reference: shown in the server's order, values as sent (no thresholds on scores). */
function SearchDetails({ result, open }: { result: QaAnswer; open: boolean }) {
  const retrieved = result.retrieved ?? []
  const dropped = result.dropped ?? []
  return (
    <details className="mini" open={open}>
      <summary>검색 과정 · 찾은 자료 {retrieved.length}건</summary>
      <p className="hint">{searchSummary(result.interpretation, formatDateTime)}</p>
      {(result.interpretation?.notes ?? []).map((note) => (
        <p key={note} className="hint">
          {note}
        </p>
      ))}
      <ol className="citations">
        {retrieved.map((r, i) => (
          <li key={r.evidence_id ?? i}>
            {r.origin && <span className={`origin-tag origin-${r.origin}`}>{ORIGIN_LABEL[r.origin]}</span>}
            {r.kind_label} · {r.title || r.doc_id}
            {r.revision && ` · 개정 ${r.revision}`}
            {r.case_id && ` · 사례 ${r.case_id}`}
            <span className="muted">
              {r.place && ` · ${r.place}`}
              {typeof r.similarity === 'number' && ` · 유사도 ${r.similarity.toFixed(3)}`}
              {r.case_focus && ' · 질문이 부른 사례에서 먼저 찾음'}
            </span>
            <div className="muted small">{r.text}</div>
          </li>
        ))}
      </ol>
      {dropped.length > 0 && (
        <>
          <p className="hint">근거와 맞지 않아 뺀 답</p>
          <ul className="citations">
            {dropped.map((d, i) => (
              <li key={i} className="muted">
                {d.text} — {d.reason}
              </li>
            ))}
          </ul>
        </>
      )}
    </details>
  )
}

/** Evidence under an answer, by source: the cited sentence with one sentence before and after it. */
function EvidenceList({ result, docs, marks, active, onCite }: { result: QaAnswer; docs: SourceDoc[]; marks: Mark[]; active: number | null; onCite: (n: number) => void }) {
  const groups = citationGroups(result.citations)
  const found = (result.retrieved ?? []).length
  if (!groups.length)
    return (
      <p className="muted small">
        이 답에 쓴 근거가 없습니다.
        {found > 0 && ` 검색된 자료 ${found}건은 아래에 그대로 있습니다 — 답의 근거로 삼기에는 질문과 맞지 않았습니다.`}
      </p>
    )
  return groups.map((group) => (
    <section key={group.origin} className="tris" aria-label={`${group.label} 근거`}>
      {group.items.map((c) => {
        const mark = marks.find((m) => m.n === c.n)
        const key = result.key_citation?.n === c.n
        return (
          <button
            key={c.n}
            type="button"
            className={`tri tri-${group.origin}${active === c.n ? ' on' : ''}`}
            aria-pressed={active === c.n}
            onClick={(e) => {
              e.stopPropagation()
              onCite(c.n)
            }}
          >
            <span className="tri-head">
              <b>{c.n}</b>
              <span className={`origin-tag origin-${group.origin}`}>{group.label}</span>
              {key && <span className="badge badge-active">핵심 근거</span>}
              <span className="tri-title">
                {[c.kind_label, c.filename || c.title || c.doc_id, c.revision && `개정 ${c.revision}`, c.case_id && `사례 ${c.case_id}`, c.department, c.place]
                  .filter(Boolean)
                  .join(' · ')}
              </span>
            </span>
            {c.quotes.map((quote, i) => {
              // The server's own neighbours (same paragraph, adjacent table rows) come first; else the original is cut here.
              const around = contextOf(c, quote) ?? tripleOf(docs, mark, quote)
              return (
                <span key={i} className="tri-text">
                  {around.before && <span className={`near near-${group.origin}`}>{around.before} </span>}
                  <span className={`hl hl-${group.origin}`}>{around.quote}</span>
                  {around.after && <span className={`near near-${group.origin}`}> {around.after}</span>}
                </span>
              )
            })}
          </button>
        )
      })}
    </section>
  ))
}

function AnswerBubble({
  item,
  selected,
  docs,
  marks,
  active,
  onSelect,
  onCite,
  onPick,
}: {
  item: Asked
  selected: boolean
  docs: SourceDoc[]
  marks: Mark[]
  active: number | null
  onSelect: () => void
  onCite: (n: number) => void
  onPick: (question: string) => void
}) {
  const { result } = item
  const status = qaStatus(result.status)
  const found = (result.retrieved ?? []).length
  return (
    <div className={`chat-a${selected ? ' selected' : ''}`} onClick={onSelect}>
      <div className="item-head">
        <span className={`badge badge-${status.tone}`}>{status.label}</span>
        {result.scope && <span className="badge badge-neutral">{QA_SCOPE[result.scope]?.label ?? result.scope_label}</span>}
        <span className="muted small">근거 {result.citations.length}</span>
      </div>
      {result.findings.length > 0 ? (
        result.findings.map((finding, i) => (
          <p
            key={i}
            className={`finding${active !== null && finding.citations.includes(active) && selected ? ' on' : ''}`}
            onClick={(e) => {
              // A sentence leads to its evidence, like its number does.
              e.stopPropagation()
              if (finding.citations.length) onCite(finding.citations[0])
              else onSelect()
            }}
          >
            {/* With both sources searched, each sentence says which one it rests on. */}
            {result.scope === 'both' &&
              (finding.origins ?? []).map((origin) => (
                <span key={origin} className={`origin-tag origin-${origin}`}>
                  {ORIGIN_LABEL[origin]}
                </span>
              ))}
            {finding.text}
            {finding.citations.map((n) => {
              const cited = result.citations.find((c) => c.n === n)
              return (
                <button
                  key={n}
                  type="button"
                  className={`cite-link cite-${cited ? originOf(cited) : 'history'}`}
                  aria-label={`근거 ${n} 보기`}
                  aria-pressed={selected && active === n}
                  onClick={(e) => {
                    e.stopPropagation()
                    onCite(n)
                  }}
                >
                  {n}
                </button>
              )
            })}
          </p>
        ))
      ) : (
        result.answer && <p className="prewrap">{result.answer}</p>
      )}
      {/* A past case the question described matched several cases — pick one to ask again about that case. */}
      {(result.candidates ?? []).length > 0 && (
        <div className="actions">
          {(result.candidates ?? []).map((c) => (
            <button
              key={c.case_id}
              type="button"
              className="button-small button-ghost"
              title={c.label}
              onClick={(e) => {
                e.stopPropagation()
                onPick(c.question)
              }}
            >
              {c.case_id}
              {c.request ? ` · ${c.request}` : ''}
            </button>
          ))}
        </div>
      )}
      {result.notice && <p className="muted small">{result.notice}</p>}
      {selected && (
        <>
          <EvidenceList result={result} docs={docs} marks={marks} active={active} onCite={onCite} />
          <div onClick={(e) => e.stopPropagation()}>
            <SearchDetails result={result} open={result.citations.length === 0 && found > 0} />
          </div>
          <p className="muted small">{answerMeta(result)}</p>
        </>
      )}
    </div>
  )
}

/** What the answer itself carries about the pieces it read (texts cut short) — shown until the whole documents arrive. */
const retrievedPieces = (result: QaAnswer): QaChunk[] =>
  (result.retrieved ?? [])
    .filter((r) => originOf(r) === 'history' && result.citations.some((c) => c.evidence_id === r.evidence_id))
    .map((r) => ({ ...r, members: [] }))

export function ChatbotPage({ popup = false }: { popup?: boolean }) {
  const me = useMe()
  const scopes = me.scopes
  const [params] = useSearchParams()
  const [scopeIndex, setScopeIndex] = useState(0)
  const [question, setQuestion] = useState('')
  const [rfqId, setRfqId] = useState(() => params.get('rfq') ?? '')
  // Which source to search once an RFQ is chosen. The chatbot starts as an RFQ assistant: the current RFQ only.
  const [pickedScope, setPickedScope] = useState<QaScope>('rfq')
  const [switched, setSwitched] = useState(false)
  const [asOf, setAsOf] = useState('')
  const [department, setDepartment] = useState('')
  const [pending, setPending] = useState<{ since: number; question: string } | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [asked, setAsked] = useState<Asked[]>([])
  const [selected, setSelected] = useState<{ key: number; n: number | null } | null>(null)
  const [docKey, setDocKey] = useState('')
  const end = useRef<HTMLDivElement>(null)

  // RFQ choices and the model badge are conveniences: the page works without them.
  const lists = useLoad(async () => {
    const [workflows, intakes] = await Promise.all([listWorkflows(), listIntakes()])
    return { workflows, intakes }
  }, 'chatbot-lists')
  const model = useLoad<QaModel | null>(() => getQaModel().catch(() => null), 'chatbot-model')

  // The main window points this window at another RFQ; the conversation stays.
  useEffect(() => {
    const listen = (event: MessageEvent) => {
      const context = contextFrom(event, window.location.origin)
      if (!context) return
      setRfqId(context.rfqId)
      setSwitched(true)
      setSelected(null)
      setDocKey('')
    }
    window.addEventListener('message', listen)
    return () => window.removeEventListener('message', listen)
  }, [])

  const rfqs = lists.data ? rfqChoices(scopes, lists.data.workflows, lists.data.intakes) : []
  const chosen = rfqs.find((r) => r.id === rfqId)
  // An RFQ fixes the company and division; without one the scope selector does.
  const scope = (chosen && scopes.find((s) => s.company === chosen.company && s.division === chosen.division)) ?? scopes[scopeIndex]
  const rfq = lists.data && !chosen ? '' : rfqId
  const dept = scope?.departments.includes(department) ? department : ''
  const conditions = [asOf && `기준일 ${asOf}`, dept && `부서 ${dept}`].filter(Boolean)
  // Without an RFQ only the past work history can be searched; the RFQ choice is kept for when one is picked.
  const hasRfq = Boolean(rfq)
  const searchScope = scopeFor(pickedScope, hasRfq)
  const scopeInfo = QA_SCOPE[searchScope]
  const shown = asked.find((a) => a.key === selected?.key)
  const active = shown ? (selected?.n ?? null) : null

  // The documents on the left: the RFQ of the chosen answer (else the one picked now) and, for an answer that used
  // the past history, the whole text of each past document it cites (read from the history index, no model call).
  // A document that cannot be read stays as the pieces the answer itself carries.
  const docsRfq = shown?.request.rfq_id ?? rfq
  const original = useLoad(async () => (docsRfq ? getIntakeChunks(docsRfq) : null), `chatbot-original:${docsRfq}`)
  const cited = shown ? citedHistory(shown.result.citations) : []
  const usesHistory = Boolean(shown?.result.citations.some((c) => originOf(c) === 'history'))
  const whole = useLoad<SourceDoc[]>(async () => {
    if (!shown || !cited.length) return []
    const { request } = shown
    const read = await Promise.all(
      cited.map((ref) =>
        getHistoryDocument(request, { ...ref, as_of: request.as_of })
          .then((document) => historyDoc(document))
          .catch(() => null),
      ),
    )
    return read.filter((doc): doc is SourceDoc => doc !== null)
  }, `chatbot-history:${shown && cited.length ? shown.key : ''}`)
  const past = shown && usesHistory ? preferWhole(whole.data ?? [], historyDocs(retrievedPieces(shown.result), shown.result.citations)) : []
  const all = [...rfqDocs(original.data), ...past]
  const marks = shown ? marksOf(shown.result, all) : []
  // Of the past history only the documents the answer cites get a tab.
  const docs = all.filter((d) => d.origin === 'current_rfq' || marks.some((m) => m.doc === d.key))

  const toEnd = () => requestAnimationFrame(() => end.current?.scrollIntoView({ block: 'end', behavior: 'smooth' }))

  function cite(item: Asked, n: number) {
    setSelected({ key: item.key, n })
    const place = marks.find((m) => m.n === n)
    // Another answer's documents are not on screen yet: the tab follows once they are (`docKey` empty = by the mark).
    setDocKey(item.key === shown?.key && place ? place.doc : '')
  }
  const markDoc = marks.find((m) => m.n === active)?.doc ?? ''

  async function submit(event: FormEvent) {
    event.preventDefault()
    const text = question.trim()
    if (!scope || !text || pending) return
    setPending({ since: Date.now(), question: text })
    setError(null)
    setQuestion('')
    toEnd()
    try {
      const request: Question = {
        company: scope.company,
        division: scope.division,
        question: text,
        scope: searchScope,
        ...(rfq && searchScope !== 'history' ? { rfq_id: rfq } : {}),
        ...(asOf ? { as_of: new Date(`${asOf}T23:59:59`).toISOString() } : {}),
        ...(dept ? { department: dept } : {}),
      }
      const result = await askQuestion(request)
      const key = (asked.at(-1)?.key ?? 0) + 1
      setAsked((items) => [...items, { key, request, result }].slice(-20))
      setSelected({ key, n: result.key_citation?.n ?? result.citations[0]?.n ?? null })
      setDocKey('')
      toEnd()
    } catch (reason) {
      setError(reason)
      setQuestion(text)
    } finally {
      setPending(null)
    }
  }

  if (!scope) return <div className="card empty">챗봇을 쓸 수 있는 회사 · 사업부 권한이 없습니다.</div>

  const badge = model.data && (
    <span className="badge badge-neutral" title={model.data.host}>
      {model.data.external ? '외부 API' : '자가 모델'} · {model.data.model}
    </span>
  )

  const chatPane = (
    <div className="chat-pane">
      <div className="chat-head">
        <Icon name="chat" />
        <strong>챗봇</strong>
        {badge}
        {asked.length > 0 && (
          <button
            type="button"
            className="button-small button-ghost"
            onClick={() => {
              setAsked([])
              setSelected(null)
              setDocKey('')
            }}
          >
            대화 비우기
          </button>
        )}
      </div>
      <div className="chat-log">
        {asked.length === 0 && !pending && (
          <div className="chat-empty">
            <p className="muted">{scopeInfo.label}에서 찾습니다. 예시를 누르면 질문 칸에 들어갑니다.</p>
            <div className="chat-examples">
              {scopeInfo.examples.map((example) => (
                <button key={example} type="button" className="button-small button-ghost" onClick={() => setQuestion(example)}>
                  {example}
                </button>
              ))}
            </div>
          </div>
        )}
        {asked.map((item) => (
          <div key={item.key} className="chat-turn">
            <div className="chat-q">{item.result.question}</div>
            <AnswerBubble
              item={item}
              selected={item.key === shown?.key}
              docs={docs}
              marks={marks}
              active={active}
              onSelect={() => {
                if (item.key === shown?.key) return
                setSelected({ key: item.key, n: item.result.key_citation?.n ?? null })
                setDocKey('')
              }}
              onCite={(n) => cite(item, n)}
              onPick={(text) => setQuestion(text)}
            />
          </div>
        ))}
        {pending && (
          <div className="chat-turn">
            <div className="chat-q">{pending.question}</div>
            <div className="chat-a muted">
              근거를 찾아 답을 만드는 중… <Elapsed since={pending.since} />
            </div>
          </div>
        )}
        <div ref={end} />
      </div>

      <form className="chat-form form" onSubmit={submit}>
        <ErrorBox error={error} />
        {switched && chosen && <p className="hint">검토 중인 RFQ를 {chosen.label}(으)로 바꿨습니다. 앞 대화는 그대로 둡니다.</p>}
        <div className="scope-bar">
          <div className="seg" role="group" aria-label="검색 범위">
            {SCOPE_ORDER.map((id) => (
              <button
                key={id}
                type="button"
                className={`scope-${id}`}
                aria-pressed={searchScope === id}
                disabled={!hasRfq && id !== 'history'}
                title={!hasRfq && id !== 'history' ? 'RFQ를 고르면 켤 수 있습니다.' : QA_SCOPE[id].hint}
                onClick={() => setPickedScope(id)}
              >
                {id === 'both' ? '둘 다' : QA_SCOPE[id].label}
              </button>
            ))}
          </div>
          <select
            className="scope-rfq"
            aria-label="현재 RFQ 고르기"
            value={rfq}
            onChange={(e) => {
              setRfqId(e.target.value)
              setSwitched(false)
              setSelected(null)
              setDocKey('')
            }}
          >
            <option value="">RFQ 고르지 않음</option>
            {rfqs.map((r) => (
              <option key={r.id} value={r.id}>
                {r.label}
              </option>
            ))}
          </select>
        </div>
        <div className="ask-row">
          <textarea
            rows={2}
            value={question}
            maxLength={2000}
            placeholder={`${scopeInfo.label}에 묻기`}
            aria-label="질문"
            onChange={(e) => setQuestion(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) e.currentTarget.form?.requestSubmit()
            }}
          />
          <button type="submit" className="button" disabled={!question.trim() || pending !== null}>
            {pending ? '찾는 중…' : '묻기'}
          </button>
        </div>
        <p className="hint">
          {scopeInfo.hint}
          {!hasRfq && ' RFQ를 고르면 현재 RFQ에서 찾거나 둘을 함께 볼 수 있습니다.'} Ctrl(⌘) + Enter로 보냅니다. 질문마다 따로 찾습니다.
        </p>
        <details className="mini">
          <summary>
            그 밖의 조건 — {scope.company} {scope.division}
            {conditions.length ? ` · ${conditions.join(' · ')}` : ' · 기준일 지금 · 부서 전체'}
          </summary>
          <div className="grid-2">
            {scopes.length > 1 && !chosen && (
              <label>
                회사 · 사업부
                <select value={scopeIndex} onChange={(e) => setScopeIndex(Number(e.target.value))}>
                  {scopes.map((s, i) => (
                    <option key={`${s.company}/${s.division}`} value={i}>
                      {s.company} {s.division}
                    </option>
                  ))}
                </select>
              </label>
            )}
            <label>
              기준일
              <input type="date" value={asOf} onChange={(e) => setAsOf(e.target.value)} />
            </label>
            <label>
              부서 이력만
              <select value={dept} onChange={(e) => setDepartment(e.target.value)}>
                <option value="">전체</option>
                {scope.departments.map((d) => (
                  <option key={d} value={d}>
                    {d}
                  </option>
                ))}
              </select>
            </label>
          </div>
          <p className="hint">기준일을 비우면 지금입니다. 기준일 · 부서는 과거 업무 이력을 찾을 때만 씁니다.</p>
        </details>
      </form>
    </div>
  )

  return (
    <section className={popup ? 'chat-window' : undefined}>
      {popup && (
        <header className="chat-window-head">
          <strong className="brand">
            <span className="brand-mark" aria-hidden="true" />
            OptiDocu 챗봇
          </strong>
          <span className="muted small">
            {me.actor} · {scope.company} {scope.division}
          </span>
        </header>
      )}
      <h1 className="sr-only">챗봇</h1>
      <div className="chat-layout">
        <DocViewer
          docs={docs}
          marks={marks}
          active={active}
          docKey={docKey || markDoc}
          onDoc={setDocKey}
          onMark={(n) => shown && cite(shown, n)}
          actions={(doc) =>
            doc.origin === 'history' ? (
              <Link className="button button-small button-ghost" to={historyLink(openOf(doc), shown?.result.question)} target={popup ? '_blank' : undefined}>
                <Icon name="db" />
                이력에서 열기
              </Link>
            ) : (
              <button
                type="button"
                className="button-small button-ghost"
                onClick={() =>
                  downloadDocument(docsRfq, doc.key.slice('rfq:'.length))
                    .then((blob) => saveBlob(blob, doc.name))
                    .catch(setError)
                }
              >
                <Icon name="down" />
                원본 받기
              </button>
            )
          }
          empty={
            original.loading && docsRfq ? (
              <p className="muted">원문을 불러오는 중…</p>
            ) : original.error ? (
              <ErrorBox error={original.error} onRetry={original.reload} />
            ) : (
              <p className="muted">
                <Icon name="doc" />
                {rfqs.length ? 'RFQ를 고르면 그 원문이 여기에 열립니다.' : '답에 쓴 근거의 원문이 여기에 열립니다.'}
                <br />
                답의 문장이나 번호를 누르면 근거 문장을 짚고, 앞뒤 한 문장을 옅게 함께 보입니다.
              </p>
            )
          }
        />
        {chatPane}
      </div>
    </section>
  )
}
