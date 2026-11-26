import { useEffect, useState, type FormEvent } from 'react'
import { askQuestion, getQaModel, listIntakes, listWorkflows } from '../api/endpoints'
import type { QaAnswer, QaModel } from '../api/types'
import { ErrorBox } from '../components/ErrorBox'
import { formatDateTime } from '../lib/format'
import { answerMeta, qaStatus, rfqChoices, searchSummary } from '../lib/qa'
import { useLoad } from '../lib/useLoad'
import { useMe } from '../sessionContext'

// B 파이프라인 · 문서 · 이력 질의응답 (WBS 1.2 · 화면 1.3.2)
// 답은 근거 문장 번호로만 만들고, 인용은 원문 문장 그대로다. 근거가 없으면 지어내지 않고 그렇다고 알린다.

const EXAMPLES = [
  '비슷한 요청은 어떤 부서가 검토했나요?',
  '이 조건의 근거 문서는 무엇인가요?',
  '초도품 검사 성적서는 언제까지 제출하나요?',
]

interface Asked {
  key: number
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

function Answer({ asked }: { asked: Asked }) {
  const { key, result } = asked
  const anchor = (n: number) => `qa-${key}-cite-${n}`
  return (
    <div className="toggle-body">
      <span className="muted small">{answerMeta(result)}</span>
      {result.notice && (
        <div className={`notice ${result.status === 'answered' ? 'notice-review' : 'notice-warn'}`}>{result.notice}</div>
      )}
      {result.findings.length > 0 ? (
        <ul className="stack">
          {result.findings.map((finding, i) => (
            <li key={i} className="statement">
              {/* One inline run so the citation numbers follow the sentence (.statement stacks its children). */}
              <span>
                {finding.text}
                {finding.citations.map((n) => (
                  <a key={n} href={`#${anchor(n)}`} className="muted">
                    {' '}[{n}]
                  </a>
                ))}
              </span>
            </li>
          ))}
        </ul>
      ) : (
        result.answer && <p className="prewrap">{result.answer}</p>
      )}
      {result.citations.length > 0 && (
        <div>
          <strong>근거</strong>
          <ol className="citations">
            {result.citations.map((c) => (
              <li key={c.n} id={anchor(c.n)}>
                <strong>[{c.n}]</strong> {c.kind_label} · {c.title || c.doc_id}
                {c.revision && ` · 개정 ${c.revision}`}
                {c.case_id && ` · 사례 ${c.case_id}`}
                {c.department && ` · ${c.department}`}
                {c.place && <span className="muted"> · {c.place}</span>}
                {c.effective_from && <span className="muted"> · 시행 {c.effective_from.slice(0, 10)}</span>}
                {c.quotes.map((quote, i) => (
                  <blockquote key={i}>{quote}</blockquote>
                ))}
              </li>
            ))}
          </ol>
        </div>
      )}
      <SearchDetails result={result} />
    </div>
  )
}

export function QaPage() {
  const me = useMe()
  const scopes = me.scopes
  const [scopeIndex, setScopeIndex] = useState(0)
  const [question, setQuestion] = useState('')
  const [rfqId, setRfqId] = useState('')
  const [asOf, setAsOf] = useState('')
  const [department, setDepartment] = useState('')
  const [busySince, setBusySince] = useState<number | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [asked, setAsked] = useState<Asked[]>([])
  const scope = scopes[scopeIndex]
  // RFQ choices and the model badge are conveniences: the page works without them.
  const lists = useLoad(async () => {
    const [workflows, intakes] = await Promise.all([listWorkflows(), listIntakes()])
    return { workflows, intakes }
  }, 'qa-lists')
  const model = useLoad<QaModel | null>(() => getQaModel().catch(() => null), 'qa-model')
  const rfqs = scope && lists.data ? rfqChoices(scope, lists.data.workflows, lists.data.intakes) : []
  const options = [
    rfqId && (rfqs.find((r) => r.id === rfqId)?.label ?? '이번 RFQ'),
    asOf && `기준일 ${asOf}`,
    department && `부서 ${department}`,
  ].filter(Boolean)

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (!scope || !question.trim() || busySince) return
    setBusySince(Date.now())
    setError(null)
    try {
      const result = await askQuestion({
        company: scope.company,
        division: scope.division,
        question: question.trim(),
        ...(rfqId ? { rfq_id: rfqId } : {}),
        ...(asOf ? { as_of: new Date(`${asOf}T23:59:59`).toISOString() } : {}),
        ...(department ? { department } : {}),
      })
      setAsked((items) => [{ key: (items[0]?.key ?? 0) + 1, result }, ...items].slice(0, 10))
      setQuestion('')
    } catch (reason) {
      setError(reason)
    } finally {
      setBusySince(null)
    }
  }

  if (!scope) return <div className="card empty">질의응답을 쓸 수 있는 회사 · 사업부 권한이 없습니다.</div>

  return (
    <section>
      <div className="page-head">
        <div>
          <h1>질의응답</h1>
          <p className="muted">사내 문서 · 과거 RFQ 처리 이력에서 근거를 찾아 답합니다. 근거가 없으면 답을 지어내지 않습니다.</p>
        </div>
        {model.data && (
          <span className="badge badge-neutral" title={model.data.host}>
            {model.data.external ? '외부 API' : '자가 모델'} · {model.data.model}
          </span>
        )}
      </div>

      <form className="card form" onSubmit={submit}>
        <label>
          질문
          <textarea
            rows={3}
            value={question}
            maxLength={2000}
            placeholder={EXAMPLES[0]}
            onChange={(e) => setQuestion(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) e.currentTarget.form?.requestSubmit()
            }}
          />
        </label>
        <div className="actions">
          {EXAMPLES.map((example) => (
            <button key={example} type="button" className="button-small button-ghost" onClick={() => setQuestion(example)}>
              {example}
            </button>
          ))}
        </div>

        <details className="mini">
          <summary>
            검색 조건 — {scope.company} {scope.division}
            {options.length ? ` · ${options.join(' · ')}` : ' · 과거 이력 · 사내 문서 전체'}
          </summary>
          <div className="grid-2">
            {scopes.length > 1 && (
              <label>
                회사 · 사업부
                <select
                  value={scopeIndex}
                  onChange={(e) => {
                    setScopeIndex(Number(e.target.value))
                    setRfqId('')
                    setDepartment('')
                  }}
                >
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
              <select value={rfqId} onChange={(e) => setRfqId(e.target.value)}>
                <option value="">고르지 않음 — 과거 이력 · 사내 문서만</option>
                {rfqs.map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.label}
                  </option>
                ))}
              </select>
              <span className="hint">고르면 그 RFQ에서 내가 볼 수 있는 고객 요구도 근거로 씁니다.</span>
            </label>
            <label>
              기준일
              <input type="date" value={asOf} onChange={(e) => setAsOf(e.target.value)} />
              <span className="hint">비우면 지금. 그날 효력이 있던 문서로 찾습니다.</span>
            </label>
            <label>
              부서 이력만
              <select value={department} onChange={(e) => setDepartment(e.target.value)}>
                <option value="">전체</option>
                {scope.departments.map((d) => (
                  <option key={d} value={d}>
                    {d}
                  </option>
                ))}
              </select>
            </label>
          </div>
        </details>

        <div className="actions">
          <button type="submit" className="button" disabled={!question.trim() || busySince !== null}>
            {busySince ? '답을 만드는 중…' : '묻기'}
          </button>
          {busySince ? (
            <span className="muted">
              <Elapsed since={busySince} /> 지났습니다. 자가 모델(CPU)은 1~2분 걸릴 수 있습니다.
            </span>
          ) : (
            <span className="hint">Ctrl(⌘) + Enter로도 묻습니다.</span>
          )}
        </div>
      </form>

      <ErrorBox error={error} />

      {asked.length > 0 && (
        <ul className="stack">
          {asked.map((item, i) => {
            const status = qaStatus(item.result.status)
            return (
              <li key={item.key}>
                {/* The newest answer stays open; earlier ones fold away like the review screen's questions. */}
                <details className="toggle" open={i === 0}>
                  <summary>
                    <span className={`badge badge-${status.tone}`}>{status.label}</span>
                    <span className="summary-text">Q. {item.result.question}</span>
                    <span className="muted small">근거 {item.result.citations.length}</span>
                  </summary>
                  <Answer asked={item} />
                </details>
              </li>
            )
          })}
        </ul>
      )}
    </section>
  )
}
