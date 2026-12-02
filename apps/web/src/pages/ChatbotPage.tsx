import { useEffect, useRef, useState, type FormEvent } from 'react'
import { useSearchParams } from 'react-router-dom'
import { askQuestion, getQaModel, listIntakes, listWorkflows } from '../api/endpoints'
import type { QaAnswer, QaCitation, QaModel } from '../api/types'
import { ErrorBox } from '../components/ErrorBox'
import { contextFrom } from '../lib/chatbot'
import { formatDateTime } from '../lib/format'
import { answerMeta, citationGroups, ORIGIN_LABEL, QA_SCOPE, qaStatus, rfqChoices, scopeOf, searchSummary, toggleScope } from '../lib/qa'
import { useLoad } from '../lib/useLoad'
import { useMe } from '../sessionContext'

// CHATBOT — B 파이프라인 · 문서 · 이력 질의응답 (WBS 1.2 · 화면 1.3.2)
// 답은 근거 문장 번호로만 만들고, 인용은 원문 문장 그대로다. 근거가 없으면 지어내지 않고 그렇다고 알린다.
// 왼쪽은 대화, 오른쪽은 고른 답의 근거다. 새 창으로 열어 RFQ 원문 · 배정 화면 옆에 두고 물을 수 있다.
// 어디에서 찾을지는 토글 둘(현재 RFQ · 과거 업무 이력)로 고른다 — 하나씩 또는 둘 다(11/28 회의 · 검색 범위 세 갈래).

interface Asked {
  key: number
  result: QaAnswer
}

const citeId = (key: number, n: number) => `chat-${key}-cite-${n}`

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

function AnswerBubble({
  item,
  selected,
  onSelect,
  onCite,
  onPick,
}: {
  item: Asked
  selected: boolean
  onSelect: () => void
  onCite: (n: number) => void
  onPick: (question: string) => void
}) {
  const { result } = item
  const status = qaStatus(result.status)
  return (
    <div className={`chat-a${selected ? ' selected' : ''}`} onClick={onSelect}>
      <div className="item-head">
        <span className={`badge badge-${status.tone}`}>{status.label}</span>
        {result.scope && <span className="badge badge-neutral">{QA_SCOPE[result.scope]?.label ?? result.scope_label}</span>}
        <span className="muted small">근거 {result.citations.length}</span>
      </div>
      {result.findings.length > 0 ? (
        result.findings.map((finding, i) => (
          <p key={i}>
            {/* With both sources searched, each sentence says which one it rests on. */}
            {result.scope === 'both' &&
              (finding.origins ?? []).map((origin) => (
                <span key={origin} className={`origin-tag origin-${origin}`}>
                  {ORIGIN_LABEL[origin]}
                </span>
              ))}
            {finding.text}
            {finding.citations.map((n) => (
              <button
                key={n}
                type="button"
                className="cite-link"
                onClick={(e) => {
                  e.stopPropagation()
                  onCite(n)
                }}
              >
                [{n}]
              </button>
            ))}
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
    </div>
  )
}

function EvidenceQuote({ citation, quote, isKey }: { citation: QaCitation; quote: string; isKey: boolean }) {
  const neighbours = citation.contexts?.find((entry) => entry.quote === quote)?.neighbours ?? []
  const before = neighbours.filter((row) => row.before && row.needed)
  const after = neighbours.filter((row) => !row.before && row.needed)
  const more = neighbours.filter((row) => !row.needed)
  const context = (rows: typeof neighbours) => rows.map((row, i) => (
    <p key={i}>{row.text}{row.place && <small className="muted"> · {row.place}</small>}</p>
  ))
  return (
    <div>
      {context(before)}
      <blockquote className={isKey ? 'key-quote' : undefined}>{quote}</blockquote>
      {context(after)}
      {more.length > 0 && <details><summary>앞뒤 문맥 보기</summary>{context(more)}</details>}
    </div>
  )
}

function Evidence({ c, id, active, keyQuote }: { c: QaCitation; id: string; active: boolean; keyQuote: string | null }) {
  return (
    <li id={id} className={`evidence${active ? ' active' : ''}${keyQuote !== null ? ' key' : ''}`}>
      <div>
        <strong>[{c.n}]</strong> {c.kind_label} · {c.title || c.doc_id}
        {c.revision && ` · 개정 ${c.revision}`}
        {c.case_id && ` · 사례 ${c.case_id}`}
        {c.department && ` · ${c.department}`}
        {keyQuote !== null && <span className="badge badge-active key-mark">핵심 근거</span>}
      </div>
      <span className="muted small">
        {[c.place, c.effective_from && `시행 ${c.effective_from.slice(0, 10)}`].filter(Boolean).join(' · ')}
      </span>
      {c.quotes.map((quote, i) => (
        <EvidenceQuote key={i} citation={c} quote={quote} isKey={quote === keyQuote} />
      ))}
    </li>
  )
}

function EvidencePane({ item, active }: { item: Asked | undefined; active: number | null }) {
  if (!item) return <p className="muted">질문하면 답에 쓴 근거가 여기에 나옵니다. 답의 [번호]를 누르면 그 근거를 강조합니다.</p>
  const { key, result } = item
  const groups = citationGroups(result.citations)
  const found = (result.retrieved ?? []).length
  return (
    <>
      <p className="muted small">
        Q. {result.question}
        <br />
        {answerMeta(result)}
      </p>
      {groups.length > 0 ? (
        // Evidence is listed by source, never mixed: the current RFQ first, then the past work history.
        groups.map((group) => (
          <section key={group.origin} className="evidence-group">
            <h4>
              <span className={`origin-tag origin-${group.origin}`}>{group.label}</span>
              <span className="muted small">근거 {group.items.length}</span>
            </h4>
            <ol className="stack">
              {group.items.map((c) => (
                <Evidence
                  key={c.n}
                  c={c}
                  id={citeId(key, c.n)}
                  active={active === c.n}
                  keyQuote={result.key_citation?.n === c.n ? result.key_citation.quote : null}
                />
              ))}
            </ol>
          </section>
        ))
      ) : (
        <p className="muted">
          이 답에 쓴 근거가 없습니다.
          {found > 0 && ` 검색된 자료 ${found}건은 아래에 그대로 있습니다 — 답의 근거로 삼기에는 질문과 맞지 않았습니다.`}
        </p>
      )}
      <SearchDetails result={result} open={groups.length === 0 && found > 0} />
    </>
  )
}

export function ChatbotPage({ popup = false }: { popup?: boolean }) {
  const me = useMe()
  const scopes = me.scopes
  const [params] = useSearchParams()
  const [scopeIndex, setScopeIndex] = useState(0)
  const [question, setQuestion] = useState('')
  const [rfqId, setRfqId] = useState(() => params.get('rfq') ?? '')
  // Which sources to search once an RFQ is chosen. The chatbot starts as an RFQ assistant: the current RFQ only.
  const [sources, setSources] = useState({ rfq: true, history: false })
  const [switched, setSwitched] = useState(false)
  const [asOf, setAsOf] = useState('')
  const [department, setDepartment] = useState('')
  const [pending, setPending] = useState<{ since: number; question: string } | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [asked, setAsked] = useState<Asked[]>([])
  const [selected, setSelected] = useState<{ key: number; n: number | null } | null>(null)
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
  const picked = hasRfq ? sources : { rfq: false, history: true }
  const searchScope = scopeOf(picked.rfq, picked.history, hasRfq)
  const scopeInfo = searchScope ? QA_SCOPE[searchScope] : null
  const shown = asked.find((a) => a.key === selected?.key) ?? asked.at(-1)

  const toEnd = () => requestAnimationFrame(() => end.current?.scrollIntoView({ block: 'end', behavior: 'smooth' }))

  function cite(key: number, n: number) {
    setSelected({ key, n })
    requestAnimationFrame(() => document.getElementById(citeId(key, n))?.scrollIntoView({ block: 'nearest', behavior: 'smooth' }))
  }

  async function submit(event: FormEvent) {
    event.preventDefault()
    const text = question.trim()
    if (!scope || !text || pending || !searchScope) return
    setPending({ since: Date.now(), question: text })
    setError(null)
    setQuestion('')
    toEnd()
    try {
      const result = await askQuestion({
        company: scope.company,
        division: scope.division,
        question: text,
        scope: searchScope,
        ...(rfq && searchScope !== 'history' ? { rfq_id: rfq } : {}),
        ...(asOf ? { as_of: new Date(`${asOf}T23:59:59`).toISOString() } : {}),
        ...(dept ? { department: dept } : {}),
      })
      const key = (asked.at(-1)?.key ?? 0) + 1
      setAsked((items) => [...items, { key, result }].slice(-20))
      setSelected({ key, n: null })
      toEnd()
    } catch (reason) {
      setError(reason)
      setQuestion(text)
    } finally {
      setPending(null)
    }
  }

  if (!scope) return <div className="card empty">CHATBOT을 쓸 수 있는 회사 · 사업부 권한이 없습니다.</div>

  const badge = model.data && (
    <span className="badge badge-neutral" title={model.data.host}>
      {model.data.external ? '외부 API' : '자가 모델'} · {model.data.model}
    </span>
  )

  return (
    <section className={popup ? 'chat-window' : undefined}>
      {popup ? (
        <header className="chat-window-head">
          <strong className="brand">OptiDocu CHATBOT</strong>
          {badge}
          <span className="muted small">
            {me.actor} · {scope.company} {scope.division}
          </span>
        </header>
      ) : (
        <div className="page-head">
          <h1>CHATBOT</h1>
          {badge}
        </div>
      )}

      <div className="chat-layout">
        <div className="chat-pane">
          <div className="chat-log">
            {asked.length === 0 && !pending && (
              <div className="chat-empty">
                <p className="muted">
                  {scopeInfo ? `${scopeInfo.label}에서 찾습니다. ` : ''}예시를 누르면 질문 칸에 들어갑니다.
                </p>
                <div className="actions">
                  {(scopeInfo?.examples ?? []).map((example) => (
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
                  onSelect={() => setSelected({ key: item.key, n: null })}
                  onCite={(n) => cite(item.key, n)}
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
            <textarea
              rows={2}
              value={question}
              maxLength={2000}
              placeholder="질문을 입력하세요"
              aria-label="질문"
              onChange={(e) => setQuestion(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) e.currentTarget.form?.requestSubmit()
              }}
            />
            <div className="scope-bar" role="group" aria-label="검색 범위">
              <span className="scope-title">검색 범위</span>
              <button
                type="button"
                className="scope-toggle"
                aria-pressed={picked.rfq}
                disabled={!hasRfq}
                title={hasRfq ? QA_SCOPE.rfq.hint : 'RFQ를 고르면 켤 수 있습니다.'}
                onClick={() => setSources((current) => toggleScope(current, 'rfq', hasRfq))}
              >
                현재 RFQ
              </button>
              <button
                type="button"
                className="scope-toggle"
                aria-pressed={picked.history}
                disabled={!hasRfq}
                title={QA_SCOPE.history.hint}
                onClick={() => setSources((current) => toggleScope(current, 'history', hasRfq))}
              >
                과거 업무 이력
              </button>
              <select
                className="scope-rfq"
                aria-label="현재 RFQ 고르기"
                value={rfq}
                onChange={(e) => {
                  setRfqId(e.target.value)
                  setSwitched(false)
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
            <p className="hint">
              {scopeInfo?.hint}
              {!hasRfq && ' RFQ를 고르면 현재 RFQ에서 찾거나 둘을 함께 볼 수 있습니다.'}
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
            <div className="actions">
              <button type="submit" className="button" disabled={!question.trim() || pending !== null || !searchScope}>
                {pending ? '답을 만드는 중…' : '묻기'}
              </button>
              <span className="hint">Ctrl(⌘) + Enter · 질문마다 따로 찾습니다(앞 질문을 기억하지 않음).</span>
            </div>
          </form>
        </div>

        <aside className="evidence-pane" aria-label="근거">
          <h3>근거</h3>
          <EvidencePane item={shown} active={shown && selected?.key === shown.key ? selected.n : null} />
        </aside>
      </div>
    </section>
  )
}
