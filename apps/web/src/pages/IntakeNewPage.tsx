import { useState, type FormEvent } from 'react'
import { useNavigate } from 'react-router-dom'
import { createIntake } from '../api/endpoints'
import { ErrorBox } from '../components/ErrorBox'
import { formatBytes, ownerScopes } from '../lib/format'
import { useMe, useSession } from '../sessionContext'
import { ACCEPTED, uploadProblems } from '../lib/upload'

export function IntakeNewPage() {
  const navigate = useNavigate()
  const me = useMe()
  const { sshPopupId } = useSession()
  const scopes = sshPopupId ? ownerScopes(me) : []
  const [scopeIndex, setScopeIndex] = useState(0)
  const [rfq, setRfq] = useState<File | null>(null)
  const [attachments, setAttachments] = useState<File[]>([])
  const [fields, setFields] = useState({ customer: '', customerRequestId: '', customerRequestRev: '', receivedAt: '', replyDueAt: '', note: '' })
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)
  const problems = uploadProblems(rfq, attachments)
  const set = (key: keyof typeof fields) => (e: { target: { value: string } }) =>
    setFields((current) => ({ ...current, [key]: e.target.value }))

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (!rfq || problems.length) return
    setBusy(true)
    setError(null)
    try {
      const intake = await createIntake({ rfq, attachments, scope: scopes[scopeIndex], ...fields })
      navigate(`/rfqs/${intake.id}`)
    } catch (reason) {
      setError(reason)
    } finally {
      setBusy(false)
    }
  }

  return (
    <section>
      <div className="page-head">
        <div>
          <h1>새 RFQ 접수</h1>
          <p className="muted">
            고객 요청 원문과 첨부를 올립니다. 메일(.eml)을 올리면 메일 안의 첨부와 전달 메일은 자동으로 별도 문서가 됩니다.
          </p>
        </div>
      </div>
      <form className="card form" onSubmit={submit}>
        {scopes.length > 1 && (
          <label>
            회사 · 사업부
            <select value={scopeIndex} onChange={(e) => setScopeIndex(Number(e.target.value))}>
              {scopes.map((scope, i) => (
                <option key={i} value={i}>{scope.company} · {scope.division}</option>
              ))}
            </select>
          </label>
        )}
        <label>
          고객 요청 원문 <span className="required">필수</span>
          <input type="file" accept={ACCEPTED.join(',')} onChange={(e) => setRfq(e.target.files?.[0] ?? null)} />
        </label>
        <label>
          첨부
          <input
            type="file"
            multiple
            accept={ACCEPTED.join(',')}
            onChange={(e) => setAttachments(Array.from(e.target.files ?? []))}
          />
        </label>
        {(rfq || attachments.length > 0) && (
          <ul className="file-list">
            {[rfq, ...attachments].filter((f): f is File => !!f).map((file, i) => (
              <li key={`${file.name}-${i}`}>
                <span>{file.name}</span>
                <span className="muted">
                  {i === 0 && rfq ? '원문' : '첨부'} · {formatBytes(file.size)}
                </span>
              </li>
            ))}
          </ul>
        )}
        <div className="grid-2">
          <label>
            고객
            <input value={fields.customer} onChange={set('customer')} placeholder="예: 고객 B" />
          </label>
          <label>
            접수 시각
            <input type="datetime-local" value={fields.receivedAt} onChange={set('receivedAt')} />
            <span className="hint">비워 두면 서버의 현재 시각으로 기록합니다.</span>
          </label>
          <label>
            고객 요청번호
            <input value={fields.customerRequestId} onChange={set('customerRequestId')} placeholder="예: REQ-B-2025-0021" />
          </label>
          <label>
            요청 개정
            <input value={fields.customerRequestRev} onChange={set('customerRequestRev')} placeholder="예: 01" />
          </label>
          <label>
            회신 기한
            <input type="datetime-local" value={fields.replyDueAt} onChange={set('replyDueAt')} />
            <span className="hint">고객이 적은 회신 기한입니다. 메인 화면의 「기한이 가까운 것」에 쓰이고, 나중에 RFQ 상세에서 고칠 수 있습니다.</span>
          </label>
        </div>
        <label>
          메모
          <textarea rows={3} value={fields.note} onChange={set('note')} />
        </label>
        {rfq && problems.length > 0 && (
          <ul className="notice notice-warn">
            {problems.map((p) => (
              <li key={p}>{p}</li>
            ))}
          </ul>
        )}
        <ErrorBox error={error} />
        <div className="actions">
          <button type="submit" disabled={busy || !rfq || problems.length > 0}>
            {busy ? '접수하는 중…' : '접수'}
          </button>
        </div>
      </form>
    </section>
  )
}
