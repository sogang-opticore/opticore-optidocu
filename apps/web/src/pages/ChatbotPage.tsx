import { useEffect, useRef, useState, type FormEvent } from 'react'
import { useSearchParams } from 'react-router-dom'
import { askQuestion, getQaModel, listIntakes, listWorkflows } from '../api/endpoints'
import type { QaAnswer, QaModel } from '../api/types'
import { ErrorBox } from '../components/ErrorBox'
import { contextFrom } from '../lib/chatbot'
import { formatDateTime } from '../lib/format'
import { answerMeta, qaStatus, rfqChoices, searchSummary } from '../lib/qa'
import { useLoad } from '../lib/useLoad'
import { useMe } from '../sessionContext'

// CHATBOT — B 파이프라인 · 문서 · 이력 질의응답 (WBS 1.2 · 화면 1.3.2)
// 답은 근거 문장 번호로만 만들고, 인용은 원문 문장 그대로다. 근거가 없으면 지어내지 않고 그렇다고 알린다.
// 왼쪽은 대화, 오른쪽은 고른 답의 근거다. 새 창으로 열어 RFQ 원문 · 배정 화면 옆에 두고 물을 수 있다.

const EXAMPLES = [
  '비슷한 요청은 어떤 부서가 검토했나요?',
  '이 조건의 근거 문서는 무엇인가요?',
  '초도품 검사 성적서는 언제까지 제출하나요?',
]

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
function SearchDetails({ result }: { result: QaAnswer }) {
  const retrieved = result.retrieved ?? []
  const dropped = result.dropped ?? []
  return (
    <details className="mini">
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
            {r.kind_label} · {r.title || r.doc_id}
            {r.revision && ` · 개정 ${r.revision}`}
            <span className="muted">
              {r.place && ` · ${r.place}`}
              {typeof r.similarity === 'number' && ` · 유사도 ${r.similarity.toFixed(3)}`}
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
}: {
  item: Asked
  selected: boolean
  onSelect: () => void
  onCite: (n: number) => void
}) {
  const { result } = item
  const status = qaStatus(result.status)
  return (
    <div className={`chat-a${selected ? ' selected' : ''}`} onClick={onSelect}>
      <div className="item-head">
        <span className={`badge badge-${status.tone}`}>{status.label}</span>
        <span className="muted small">근거 {result.citations.length}</span>
      </div>
      {result.findings.length > 0 ? (
        result.findings.map((finding, i) => (
          <p key={i}>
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
      {result.notice && <p className="muted small">{result.notice}</p>}
    </div>
  )
}

function EvidencePane({ item, active }: { item: Asked | undefined; active: number | null }) {
  if (!item) return <p className="muted">질문하면 답에 쓴 근거가 여기에 나옵니다. 답의 [번호]를 누르면 그 근거를 강조합니다.</p>
  const { key, result } = item
  return (
    <>
      <p className="muted small">
        Q. {result.question}
        <br />
        {answerMeta(result)}
      </p>
      {result.citations.length > 0 ? (
        <ol className="stack">
          {result.citations.map((c) => (
            <li key={c.n} id={citeId(key, c.n)} className={`evidence${active === c.n ? ' active' : ''}`}>
              <div>
                <strong>[{c.n}]</strong> {c.kind_label} · {c.title || c.doc_id}
                {c.revision && ` · 개정 ${c.revision}`}
                {c.case_id && ` · 사례 ${c.case_id}`}
                {c.department && ` · ${c.department}`}
              </div>
              <span className="muted small">
                {[c.place, c.effective_from && `시행 ${c.effective_from.slice(0, 10)}`].filter(Boolean).join(' · ')}
              </span>
              {c.quotes.map((quote, i) => (
                <blockquote key={i}>{quote}</blockquote>
              ))}
            </li>
          ))}
        </ol>
      ) : (
        <p className="muted">이 답에 쓴 근거가 없습니다.</p>
      )}
      <SearchDetails result={result} />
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
  const conditions = [chosen?.label ?? (rfq ? '이번 RFQ' : ''), asOf && `기준일 ${asOf}`, dept && `부서 ${dept}`].filter(Boolean)
  const shown = asked.find((a) => a.key === selected?.key) ?? asked.at(-1)

  const toEnd = () => requestAnimationFrame(() => end.current?.scrollIntoView({ block: 'end', behavior: 'smooth' }))

  function cite(key: number, n: number) {
    setSelected({ key, n })
    requestAnimationFrame(() => document.getElementById(citeId(key, n))?.scrollIntoView({ block: 'nearest', behavior: 'smooth' }))
  }

  async function submit(event: FormEvent) {
    event.preventDefault()
    const text = question.trim()
    if (!scope || !text || pending) return
    setPending({ since: Date.now(), question: text })
    setError(null)
    setQuestion('')
    toEnd()
    try {
      const result = await askQuestion({
        company: scope.company,
        division: scope.division,
        question: text,
        ...(rfq ? { rfq_id: rfq } : {}),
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
          <div>
            <h1>CHATBOT</h1>
            <p className="muted">사내 문서 · 과거 RFQ 처리 이력에서 근거를 찾아 답합니다. 근거가 없으면 답을 지어내지 않습니다.</p>
          </div>
          {badge}
        </div>
      )}

      <div className="chat-layout">
        <div className="chat-pane">
          <div className="chat-log">
            {asked.length === 0 && !pending && (
              <div className="chat-empty">
                <p className="muted">무엇이든 물어보세요. 예시를 누르면 질문 칸에 들어갑니다.</p>
                <div className="actions">
                  {EXAMPLES.map((example) => (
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
            <details className="mini">
              <summary>
                검색 조건 — {scope.company} {scope.division}
                {conditions.length ? ` · ${conditions.join(' · ')}` : ' · 과거 이력 · 사내 문서 전체'}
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
                  이번 RFQ
                  <select
                    value={rfq}
                    onChange={(e) => {
                      setRfqId(e.target.value)
                      setSwitched(false)
                    }}
                  >
                    <option value="">고르지 않음 — 과거 이력 · 사내 문서만</option>
                    {rfqs.map((r) => (
                      <option key={r.id} value={r.id}>
                        {r.label}
                      </option>
                    ))}
                  </select>
                </label>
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
              <p className="hint">RFQ를 고르면 그 RFQ에서 내가 볼 수 있는 고객 요구도 근거로 씁니다. 기준일을 비우면 지금입니다.</p>
            </details>
            <div className="actions">
              <button type="submit" className="button" disabled={!question.trim() || pending !== null}>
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
