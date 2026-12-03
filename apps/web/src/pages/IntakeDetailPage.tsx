import { useState, type FormEvent } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { ApiError } from '../api/client'
import { downloadDocument, getIntake, getWorkflow, listWorkflows, setReplyDue, startWorkflow } from '../api/endpoints'
import type { Intake, Me, WorkflowView } from '../api/types'
import { ErrorBox } from '../components/ErrorBox'
import { StageSteps } from '../components/StageSteps'
import { saveBlob } from '../lib/download'
import { formatBytes, formatDateTime, ownerScopes } from '../lib/format'
import { daysLeft, dday, localInput } from '../lib/home'
import { useLoad } from '../lib/useLoad'
import { useMe } from '../sessionContext'

const FORMAT_LABELS: Record<string, string> = {
  markdown: 'Markdown',
  pdf: 'PDF',
  docx: 'Word',
  xlsx: 'Excel',
  hwp: '한글',
  hwpx: '한글(HWPX)',
  svg: 'SVG 도면',
  email: '메일',
}

async function save(intakeId: string, documentId: string, filename: string) {
  saveBlob(await downloadDocument(intakeId, documentId), filename)
}

function Documents({ intake }: { intake: Intake }) {
  const [error, setError] = useState<unknown>(null)
  return (
    <div className="card">
      <h2>접수 문서</h2>
      <ErrorBox error={error} />
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>#</th>
              <th>파일</th>
              <th>구분</th>
              <th>형식</th>
              <th>크기</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {intake.documents.map((doc) => (
              <tr key={doc.id}>
                <td>{doc.ordinal}</td>
                <td>{doc.filename}</td>
                <td>{doc.role === 'rfq' ? '원문' : '첨부'}</td>
                <td>{FORMAT_LABELS[doc.file_format] ?? doc.file_format}</td>
                <td>{formatBytes(doc.size)}</td>
                <td>
                  <button
                    type="button"
                    className="button-small button-ghost"
                    onClick={() => save(intake.id, doc.id, doc.filename).catch(setError)}
                  >
                    받기
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

function StartForm({ intake, scopes, onStarted }: { intake: Intake; scopes: Me['scopes']; onStarted: (view: WorkflowView) => void }) {
  const [scope, setScope] = useState(0)
  const [drawings, setDrawings] = useState<string[]>([])
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)
  const candidates = intake.documents.filter((d) => d.file_format !== 'svg')
  const svgs = intake.documents.filter((d) => d.file_format === 'svg')

  async function submit(event: FormEvent) {
    event.preventDefault()
    const chosen = scopes[scope]
    setBusy(true)
    setError(null)
    try {
      onStarted(await startWorkflow(intake.id, { company: chosen.company, division: chosen.division, drawing_ids: drawings }))
    } catch (reason) {
      setError(reason)
    } finally {
      setBusy(false)
    }
  }

  return (
    <form className="form" onSubmit={submit}>
      <label>
        회사 · 사업부
        <select value={scope} onChange={(e) => setScope(Number(e.target.value))}>
          {scopes.map((s, i) => (
            <option key={`${s.company}/${s.division}`} value={i}>
              {s.company} · {s.division}
            </option>
          ))}
        </select>
      </label>
      <fieldset>
        <legend>도면으로 읽을 문서</legend>
        {svgs.length > 0 && <p className="hint">SVG 파일({svgs.map((d) => d.filename).join(', ')})은 자동으로 도면으로 처리합니다.</p>}
        {candidates.map((doc) => (
          <label key={doc.id} className="check">
            <input
              type="checkbox"
              checked={drawings.includes(doc.id)}
              onChange={(e) =>
                setDrawings((current) => (e.target.checked ? [...current, doc.id] : current.filter((id) => id !== doc.id)))
              }
            />
            {doc.filename}
          </label>
        ))}
      </fieldset>
      <ErrorBox error={error} />
      <div className="actions">
        <button type="submit" disabled={busy}>
          {busy ? '시작하는 중…' : '검토 시작'}
        </button>
      </div>
    </form>
  )
}

function WorkflowPanel({ intake, me }: { intake: Intake; me: Me }) {
  const navigate = useNavigate()
  const scopes = ownerScopes(me).filter((s) =>
    !intake.company || (s.company === intake.company && s.division === intake.division))
  // An owner sees every started workflow of their scopes in the list. An RFQ missing there has not been started
  // (by them), and reading its workflow would only answer 404, which the browser logs as an error. Department
  // members still read it directly: their list holds only the RFQs assigned to them.
  const listed = scopes.length > 0
  const load = useLoad(
    async () =>
      listed && !(await listWorkflows()).some((w) => w.intake_id === intake.id) ? null : getWorkflow(intake.id),
    intake.id,
  )
  const view = load.data
  const denied = load.error instanceof ApiError && load.error.status === 403

  let body
  if (load.loading && view === undefined) body = <p className="muted">불러오는 중…</p>
  else if (denied) body = <p className="muted">이 RFQ의 검토 정보를 볼 권한이 없습니다.</p>
  else if (load.error) body = <ErrorBox error={load.error} onRetry={load.reload} />
  else if (!view)
    body = scopes.length ? (
      <>
        <p className="muted">아직 A 파이프라인 검토를 시작하지 않았습니다.</p>
        <StartForm intake={intake} scopes={scopes} onStarted={() => navigate(`/rfqs/${intake.id}/review`)} />
      </>
    ) : (
      <p className="muted">아직 주관 담당이 검토를 시작하지 않았습니다.</p>
    )
  else {
    const decision = view.report?.owner_decision?.decision
    body = (
      <>
        <StageSteps stage={view.stage} closed={decision === 'approve_final'} />
        <dl className="facts">
          <dt>회사 · 사업부</dt>
          <dd>
            {view.company} · {view.division}
          </dd>
          <dt>revision</dt>
          <dd>{view.revision}</dd>
          <dt>마지막 변경</dt>
          <dd>{formatDateTime(view.updated_at)}</dd>
          <dt>고객 요구 · 검토 질문</dt>
          <dd>
            {view.requirements.length} · {view.questions.length}
          </dd>
          <dt>초안 · 제출</dt>
          <dd>
            {view.drafts.length} · {view.submissions.length}
          </dd>
        </dl>
        <div className="actions">
          <Link className="button" to={`/rfqs/${intake.id}/review`}>
            검토 화면 열기
          </Link>
        </div>
      </>
    )
  }

  return (
    <div className="card">
      <h2>검토 진행</h2>
      {body}
    </div>
  )
}

/** The customer's reply deadline: shown to everyone, entered or changed by an owner of the RFQ's scope. */
function ReplyDue({ intake, canEdit, onSaved }: { intake: Intake; canEdit: boolean; onSaved: () => void }) {
  const [editing, setEditing] = useState(false)
  const [value, setValue] = useState('')
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)
  const [now] = useState(() => new Date())
  const due = intake.reply_due_at ?? null

  async function save(next: string | null) {
    setBusy(true)
    setError(null)
    try {
      await setReplyDue(intake.id, next)
      setEditing(false)
      onSaved()
    } catch (reason) {
      setError(reason)
    } finally {
      setBusy(false)
    }
  }

  if (!editing)
    return (
      <p className="due-line">
        <span className="muted">회신 기한</span>
        {due ? (
          <>
            <strong>{formatDateTime(due)}</strong>
            <span className={daysLeft(due, now) <= 3 ? 'due-d is-hot' : 'due-d'}>{dday(daysLeft(due, now))}</span>
          </>
        ) : (
          <span className="muted">적지 않음</span>
        )}
        {canEdit && (
          <button
            type="button"
            className="button-small button-ghost"
            onClick={() => {
              setValue(localInput(due))
              setEditing(true)
            }}
          >
            {due ? '고치기' : '적기'}
          </button>
        )}
      </p>
    )
  return (
    <form
      className="due-line"
      onSubmit={(event) => {
        event.preventDefault()
        if (value) void save(new Date(value).toISOString())
      }}
    >
      <label className="muted" htmlFor="reply-due">
        회신 기한
      </label>
      <input id="reply-due" type="datetime-local" value={value} onChange={(e) => setValue(e.target.value)} />
      <button type="submit" className="button-small" disabled={busy || !value}>
        저장
      </button>
      {due && (
        <button type="button" className="button-small button-ghost" disabled={busy} onClick={() => void save(null)}>
          지우기
        </button>
      )}
      <button type="button" className="button-small button-ghost" disabled={busy} onClick={() => setEditing(false)}>
        취소
      </button>
      <ErrorBox error={error} />
    </form>
  )
}

export function IntakeDetailPage() {
  const { id = '' } = useParams()
  const me = useMe()
  const load = useLoad(() => getIntake(id), id)
  const intake = load.data

  return (
    <section>
      <p>
        <Link to="/">← 목록</Link>
      </p>
      <ErrorBox error={load.error} onRetry={load.reload} />
      {load.loading && !intake && <p className="muted">불러오는 중…</p>}
      {intake && (
        <>
          <div className="page-head">
            <div>
              <h1>
                {intake.customer ?? '고객 미기재'}
                {intake.customer_request_id && <span className="muted"> · {intake.customer_request_id}</span>}
                {intake.customer_request_rev && <span className="muted"> ({intake.customer_request_rev})</span>}
              </h1>
              <p className="muted">
                접수 {formatDateTime(intake.received_at)} · 문서 {intake.documents.length}개
              </p>
              <ReplyDue
                intake={intake}
                canEdit={ownerScopes(me).some((s) => !intake.company || (s.company === intake.company && s.division === intake.division))}
                onSaved={load.reload}
              />
            </div>
          </div>
          {intake.note && <div className="card note">{intake.note}</div>}
          <div className="columns">
            <WorkflowPanel intake={intake} me={me} />
            <Documents intake={intake} />
          </div>
        </>
      )}
    </section>
  )
}
