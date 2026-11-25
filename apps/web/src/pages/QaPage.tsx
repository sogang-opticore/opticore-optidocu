import { useEffect, useState, type FormEvent } from 'react'
import { askQuestion, getQaModel, listWorkflows } from '../api/endpoints'
import type { QaAnswer, QaModel, QaStatus, WorkflowSummary } from '../api/types'
import { ErrorBox } from '../components/ErrorBox'
import { formatDateTime } from '../lib/format'
import { useMe } from '../sessionContext'

// B 파이프라인 · 문서 · 이력 질의응답 (WBS 1.2 · 화면 1.3.2 의 첫 판)
// 답은 근거 문장 번호로만 만들고, 인용은 원문 문장 그대로다. 근거가 없으면 지어내지 않고 그렇다고 알린다.

const STATUS: Record<QaStatus, { label: string; tone: string }> = {
  answered: { label: '근거 있음', tone: 'done' },
  premise_conflict: { label: '전제와 다른 근거', tone: 'warn' },
  insufficient_evidence: { label: '근거 부족', tone: 'neutral' },
  evidence_only: { label: '근거만 표시', tone: 'review' },
}

const EXAMPLES = [
  '비슷한 요청은 어떤 부서가 검토했나요?',
  '이 조건의 근거 문서는 무엇인가요?',
  '초도품 검사 성적서는 언제까지 제출하나요?',
]

function Elapsed({ since }: { since: number }) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(timer)
  }, [])
  return <span>{Math.max(0, Math.round((now - since) / 1000))}초</span>
}

function Answer({ result }: { result: QaAnswer }) {
  const status = STATUS[result.status]
  const reading = result.interpretation
  return (
    <div className="card">
      <div className="item-head">
        <span className={`badge badge-${status.tone}`}>{status.label}</span>
        <span className="muted small">
          {result.model.provider === 'local' ? '자가 모델' : '외부 API'} {result.model.model} · 모델 호출 {result.model.calls}회 ·{' '}
          {((result.timing_ms.total_ms ?? result.timing_ms.search_ms ?? 0) / 1000).toFixed(1)}초
        </span>
      </div>
      {result.notice && (
        <div className={`notice ${result.status === 'answered' ? 'notice-review' : 'notice-warn'}`}>{result.notice}</div>
      )}
      {result.findings.length > 0 && (
        <ul className="stack">
          {result.findings.map((finding, i) => (
            <li key={i} className="statement">
              {finding.text}{' '}
              {finding.citations.map((n) => (
                <a key={n} href={`#cite-${n}`} className="muted">
                  [{n}]
                </a>
              ))}
            </li>
          ))}
        </ul>
      )}
      {result.citations.length > 0 && (
        <>
          <h3>근거</h3>
          <ol className="citations">
            {result.citations.map((c) => (
              <li key={c.n} id={`cite-${c.n}`} className="source">
                <strong>[{c.n}]</strong> {c.kind_label} · {c.title || c.doc_id}
                {c.revision && ` · 개정 ${c.revision}`}
                {c.case_id && ` · 사례 ${c.case_id}`}
                {c.department && ` · ${c.department}`}
                {c.place && <span className="muted"> · {c.place}</span>}
                {c.effective_from && <span className="muted"> · 시행 {c.effective_from.slice(0, 10)}</span>}
                {c.quotes.map((quote, i) => (
                  <blockquote key={i} className="source-line">
                    {quote}
                  </blockquote>
                ))}
              </li>
            ))}
          </ol>
        </>
      )}
      <details>
        <summary>검색 조건 · 찾은 자료 {result.retrieved.length}건</summary>
        <p className="hint">
          기준 시각 {formatDateTime(reading.as_of)}(
          {reading.as_of_source === 'request' ? '지정' : reading.as_of_source === 'question' ? '질문 속 날짜' : '지금'}) · 언어{' '}
          {reading.language} · 번호 {reading.codes.join(', ') || '없음'} · 검색어 {reading.keywords.join(', ') || '질문 글'}
          {reading.department && ` · 부서 ${reading.department}`}
        </p>
        {reading.notes.map((note) => (
          <p key={note} className="hint">
            {note}
          </p>
        ))}
        <ul className="citations">
          {result.retrieved.map((r) => (
            <li key={r.evidence_id}>
              {r.kind_label} · {r.title || r.doc_id} {r.revision && `· 개정 ${r.revision}`}{' '}
              <span className="muted">
                {r.place} · 유사도 {r.similarity?.toFixed(3) ?? '—'}
              </span>
              <div className="muted small">{r.text}</div>
            </li>
          ))}
        </ul>
        {result.dropped.length > 0 && (
          <>
            <p className="hint">근거와 맞지 않아 뺀 답</p>
            <ul className="citations">
              {result.dropped.map((d, i) => (
                <li key={i} className="muted">
                  {d.text} — {d.reason}
                </li>
              ))}
            </ul>
          </>
        )}
      </details>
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
  const [workflows, setWorkflows] = useState<WorkflowSummary[]>([])
  const [model, setModel] = useState<QaModel | null>(null)
  const [busySince, setBusySince] = useState<number | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [history, setHistory] = useState<QaAnswer[]>([])
  const scope = scopes[scopeIndex]

  useEffect(() => {
    listWorkflows().then(setWorkflows, () => setWorkflows([]))
    getQaModel().then(setModel, () => setModel(null))
  }, [])

  const rfqs = workflows.filter((w) => scope && w.company === scope.company && w.division === scope.division)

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
      setHistory((items) => [result, ...items].slice(0, 10))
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
        {model && (
          <span className="badge badge-neutral" title={model.host}>
            {model.external ? '외부 API' : '자가 모델'} · {model.model}
          </span>
        )}
      </div>
      <form className="card form" onSubmit={submit}>
        <label>
          질문 <span className="required">필수</span>
          <textarea
            rows={3}
            value={question}
            maxLength={2000}
            placeholder={EXAMPLES[0]}
            onChange={(e) => setQuestion(e.target.value)}
          />
        </label>
        <div className="actions">
          {EXAMPLES.map((example) => (
            <button key={example} type="button" className="button-small button-ghost" onClick={() => setQuestion(example)}>
              {example}
            </button>
          ))}
        </div>
        <div className="grid-2">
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
          <label>
            이번 RFQ(선택)
            <select value={rfqId} onChange={(e) => setRfqId(e.target.value)}>
              <option value="">고르지 않음 — 과거 이력 · 사내 문서만</option>
              {rfqs.map((w) => (
                <option key={w.intake_id} value={w.intake_id}>
                  {w.intake_id.slice(0, 8)} · {w.stage} · {formatDateTime(w.updated_at)}
                </option>
              ))}
            </select>
          </label>
          <label>
            기준일(선택)
            <input type="date" value={asOf} onChange={(e) => setAsOf(e.target.value)} />
            <span className="hint">비우면 지금. 질문에 날짜를 쓰면 그 날짜에 효력이 있던 문서로 찾습니다.</span>
          </label>
          <label>
            부서 이력만(선택)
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
        <div className="actions">
          <button type="submit" className="button" disabled={!question.trim() || busySince !== null}>
            {busySince ? '답을 만드는 중…' : '묻기'}
          </button>
          {busySince && (
            <span className="muted">
              <Elapsed since={busySince} /> 지났습니다. 자가 모델(CPU)은 수십 초가 걸립니다.
            </span>
          )}
        </div>
      </form>
      <ErrorBox error={error} />
      {history.map((result, i) => (
        <div key={history.length - i}>
          <h2 className="section-head">Q. {result.question}</h2>
          <Answer result={result} />
        </div>
      ))}
    </section>
  )
}
