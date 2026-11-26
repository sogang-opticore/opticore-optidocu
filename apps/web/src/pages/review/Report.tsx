import { useState } from 'react'
import { exportReply, getMatrix } from '../../api/endpoints'
import type { MatrixRow, Report as ReportData, RequeryTarget, WorkflowView } from '../../api/types'
import { ErrorBox } from '../../components/ErrorBox'
import { saveBlob } from '../../lib/download'
import { formatDateTime } from '../../lib/format'
import { useLoad } from '../../lib/useLoad'
import { DECISION_LABELS, ITEM_LABELS, REVIEWER_LABELS, replyText, warningCounts } from '../../lib/workflow'
import { Badge, Citations, Section, StepButton, type StepRunner } from './common'

function RequeryRow({ target, runner }: { target: RequeryTarget; runner: StepRunner }) {
  const [message, setMessage] = useState(target.reason || target.message)
  const [open, setOpen] = useState(false)
  return (
    <li className="item">
      <div className="item-head">
        <code>{target.point_id}</code>
        <strong>{target.department}</strong>
        <span className="muted">요구 {target.requirement_id}</span>
        {!open && (
          <button type="button" className="button-small button-ghost" onClick={() => setOpen(true)} disabled={runner.busy !== null}>
            재질의
          </button>
        )}
      </div>
      <p className="muted prewrap">{target.reason}</p>
      {open && (
        <div className="form">
          <textarea rows={2} value={message} onChange={(e) => setMessage(e.target.value)} />
          <div className="actions">
            <StepButton
              runner={runner}
              action="a5/requery"
              body={{ question_id: target.question_id, department: target.department, point_id: target.point_id, message }}
              disabled={!message.trim()}
            >
              재질의 보내기
            </StepButton>
            <button type="button" className="button-ghost" onClick={() => setOpen(false)}>
              취소
            </button>
          </div>
        </div>
      )}
    </li>
  )
}

function MatrixItem({ row }: { row: MatrixRow }) {
  const tone = ITEM_LABELS[row.status]?.[1] ?? 'neutral'
  return (
    <li>
      <details className="toggle">
        <summary>
          <code>{row.requirement_id}</code>
          <Badge tone={tone}>{row.status_label}</Badge>
          <span className="summary-text">{row.requirement}</span>
          <span className="muted small">{row.departments.join(', ') || '배정 없음'}</span>
          {row.notes.length > 0 && <Badge tone="warn">확인 {row.notes.length}</Badge>}
        </summary>
        <div className="toggle-body">
          <div>
            <strong>고객 원문</strong>
            {row.citations.length ? (
              <ul className="citations">
                {row.citations.map((c, i) => (
                  <li key={i}>
                    <blockquote>{c.quote}</blockquote>
                    <span className="muted">{[c.filename, c.location].filter(Boolean).join(' · ')}</span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="muted">원문 인용이 없습니다.</p>
            )}
          </div>
          <div>
            <strong>부서 회신</strong>
            {row.replies.length ? (
              <ul className="citations">
                {row.replies.map((r) => (
                  <li key={`${r.point_id}-${r.department}`}>
                    {r.department}{' '}
                    <span className="muted">
                      {REVIEWER_LABELS[r.status] ?? r.status} · {r.point_id}
                    </span>
                    {r.quotes.map((q, i) => (
                      <div key={i} className="claim">
                        “{q}”
                      </div>
                    ))}
                  </li>
                ))}
              </ul>
            ) : (
              <p className="muted">배정된 부서 회신이 없습니다.</p>
            )}
          </div>
          <div>
            <strong>고객 회신에 넣은 문장</strong>
            {row.released.length ? (
              row.released.map((text, i) => (
                <div key={i} className="claim">
                  “{text}”
                </div>
              ))
            ) : (
              <p className="muted">아직 없습니다. 확인되면 회신에 들어갑니다.</p>
            )}
          </div>
          {row.notes.length > 0 && (
            <div>
              <strong>남은 확인</strong>
              <ul>
                {row.notes.map((note, i) => (
                  <li key={i}>{note}</li>
                ))}
              </ul>
            </div>
          )}
        </div>
      </details>
    </li>
  )
}

/** The requirement matrix of the latest A5 result; read again whenever the revision moves. */
function RequirementMatrix({ intakeId, revision }: { intakeId: string; revision: number }) {
  const matrix = useLoad(() => getMatrix(intakeId), `${intakeId}:${revision}`)
  if (matrix.error) return <ErrorBox error={matrix.error} onRetry={matrix.reload} />
  if (!matrix.data) return <p className="muted">대응표를 불러오는 중…</p>
  const rows = matrix.data.rows
  const verified = rows.filter((r) => r.status === 'verified').length
  return (
    <>
      <p className="muted">
        고객 요구 {rows.length}건 중 {verified}건 확인됨. 요구를 누르면 원문 · 부서 회신 · 회신에 넣은 문장을 봅니다.
      </p>
      <ul className="stack">
        {rows.map((row) => (
          <MatrixItem key={row.requirement_id} row={row} />
        ))}
      </ul>
    </>
  )
}

function Reply({ intakeId, report, runner }: { intakeId: string; report: ReportData; runner: StepRunner }) {
  const current = replyText(report)
  const [editing, setEditing] = useState(false)
  const [text, setText] = useState(current.text)
  const [copied, setCopied] = useState(false)
  const [downloading, setDownloading] = useState<'xlsx' | 'docx' | null>(null)
  const [error, setError] = useState<unknown>(null)
  const edit = report.owner_edit
  const final = report.final_reply
  const decided = report.owner_decision !== null

  async function download(format: 'xlsx' | 'docx') {
    setDownloading(format)
    setError(null)
    try {
      const { blob, filename } = await exportReply(intakeId, format)
      saveBlob(blob, filename ?? `rfq-${intakeId.slice(0, 8)}.${format}`)
    } catch (reason) {
      setError(reason)
    } finally {
      setDownloading(null)
    }
  }

  async function save() {
    if (await runner.run('a5/edit', { customer_draft: text })) setEditing(false)
  }

  return (
    <>
      <div className="item-head">
        {final ? (
          <>
            <Badge tone="done">최종 승인본</Badge>
            <span className="muted small">
              {final.approved_by} · {formatDateTime(final.at)} · SHA-256 {final.sha256.slice(0, 16)}
              {final.edited ? ' · 주관 담당 수정본을 승인' : ''}
            </span>
          </>
        ) : report.owner_decision?.decision === 'approve_final' ? (
          <>
            <Badge tone="done">최종 승인</Badge>
            <span className="muted small">고정본 기록 없이 승인된 회신입니다(고정본 기능 이전).</span>
          </>
        ) : edit ? (
          <>
            <Badge tone="active">주관 담당 수정본</Badge>
            <span className="muted small">
              {edit.edited_by} · {formatDateTime(edit.at)}
            </span>
          </>
        ) : (
          <Badge>생성 초안</Badge>
        )}
      </div>

      {edit && edit.warnings.length > 0 && (
        <div className="notice notice-warn">
          <div>
            <strong>수정본 확인</strong> — 저장은 됐습니다. 아래 내용이 맞는지 확인하세요.
            <ul>
              {edit.warnings.map((w, i) => (
                <li key={i}>{w}</li>
              ))}
            </ul>
          </div>
        </div>
      )}

      {editing ? (
        <div className="form">
          <textarea
            rows={Math.min(24, text.split('\n').length + 2)}
            value={text}
            onChange={(e) => setText(e.target.value)}
            aria-label="고객 회신 수정본"
          />
          <p className="hint">
            부서 회신에 없는 수치를 넣거나 부서가 확인한 문장을 지우면 경고가 붙습니다. 저장은 막지 않습니다.
          </p>
          <div className="actions">
            <button
              type="button"
              onClick={() => void save()}
              disabled={runner.busy !== null || !text.trim() || text.trim() === current.text.trim()}
            >
              {runner.busy === 'a5/edit' ? '저장 중…' : '수정본 저장'}
            </button>
            <button type="button" className="button-ghost" onClick={() => setEditing(false)} disabled={runner.busy !== null}>
              취소
            </button>
          </div>
        </div>
      ) : (
        <pre className="draft">{current.text}</pre>
      )}

      {edit && (
        <details className="mini">
          <summary>생성 초안 보기</summary>
          <pre className="draft">{report.customer_draft}</pre>
        </details>
      )}

      <ErrorBox error={error} />
      <div className="actions">
        {!decided && !editing && (
          <button
            type="button"
            className="button-ghost button-small"
            onClick={() => {
              setText(current.text)
              setEditing(true)
            }}
            disabled={runner.busy !== null}
          >
            회신 고치기
          </button>
        )}
        <button
          type="button"
          className="button-ghost button-small"
          onClick={() =>
            navigator.clipboard?.writeText(current.text).then(
              () => setCopied(true),
              () => setCopied(false),
            )
          }
        >
          {copied ? '복사했습니다' : '회신 복사'}
        </button>
        <button type="button" className="button-ghost button-small" onClick={() => void download('xlsx')} disabled={downloading !== null}>
          {downloading === 'xlsx' ? '내려받는 중…' : 'Excel로 받기'}
        </button>
        <button type="button" className="button-ghost button-small" onClick={() => void download('docx')} disabled={downloading !== null}>
          {downloading === 'docx' ? '내려받는 중…' : 'Word로 받기'}
        </button>
      </div>
      <p className="hint">
        {final
          ? '파일에는 대응표와 승인한 고정본이 들어갑니다.'
          : report.owner_decision?.decision === 'approve_final'
            ? '최종 승인한 회신은 고칠 수 없습니다. 파일에는 대응표와 승인한 회신이 들어갑니다.'
            : decided
            ? '결정을 기록한 회신은 고칠 수 없습니다. 고치려면 다시 취합하세요.'
            : edit
              ? '다시 취합하면 새 초안이 만들어지고, 이 수정본은 이전 취합 결과로만 남습니다.'
              : '파일에는 대응표와 지금 회신 글이 들어갑니다.'}
      </p>
    </>
  )
}

function ReportBody({ view, report, runner, closed }: { view: WorkflowView; report: ReportData; runner: StepRunner; closed: boolean }) {
  const warned = warningCounts(report.source_warnings)
  const targets = report.requery_targets ?? []
  return (
    <>
      <div className="item-head">
        <Badge tone={report.status === 'ready_for_review' ? 'done' : 'review'}>
          {report.status === 'ready_for_review' ? '최종 검토 가능' : '중간 회신'}
        </Badge>
        {report.generated_revision !== undefined && <span className="muted">revision {report.generated_revision} 기준</span>}
      </div>

      {report.status === 'interim' && warned.total > 0 && (
        <div className="notice notice-warn">
          원문 경고 {warned.total}건{warned.pendingReview > 0 && `(A2 검토 대기 ${warned.pendingReview}건 포함)`}이 남아 있어 이
          결과는 중간 회신으로만 결정할 수 있습니다. 경고 내용은 위쪽 “원문 확인 필요”에서 봅니다.
        </div>
      )}

      <h3>요구사항 대응표</h3>
      {report.customer_items ? (
        <RequirementMatrix intakeId={view.intake_id} revision={view.revision} />
      ) : (
        <div className="notice notice-warn">
          이전 형식의 결과입니다. 고객 요구별 완결성을 확인하려면 회신 취합을 다시 실행하세요.
        </div>
      )}

      {(report.customer_clarifications ?? []).map((c, i) => (
        <div key={i} className="notice notice-review">
          <div>
            <strong>고객 원문 상충</strong> — {c.message} (영향: {c.affected_requirement_ids.join(', ')})
            <div className="columns">
              {Object.entries(c.citations).map(([id, citations]) => (
                <div key={id}>
                  <code>{id}</code>
                  <Citations citations={citations} />
                </div>
              ))}
            </div>
            <p className="hint">부서 재질의로는 풀리지 않습니다. 어느 원문이 유효한지 고객에게 확인해야 합니다.</p>
          </div>
        </div>
      ))}

      {!closed && targets.length > 0 && (
        <>
          <h3>재질의할 항목</h3>
          {/* A long list would push the reply and the decision far down; open it on demand. */}
          <details className="toggle" open={targets.length <= 3}>
            <summary>
              <Badge tone="warn">{targets.length}건</Badge>
              <span className="summary-text">부서 · 검토 항목별로 다시 물을 내용을 확인하고 보냅니다.</span>
            </summary>
            <div className="toggle-body">
              <ul className="stack">
                {targets.map((t) => (
                  <RequeryRow key={`${t.point_id}-${t.department}`} target={t} runner={runner} />
                ))}
              </ul>
            </div>
          </details>
        </>
      )}

      <h3>고객 회신</h3>
      <Reply key={view.revision} intakeId={view.intake_id} report={report} runner={runner} />

      <h3>주관 담당 결정</h3>
      {report.owner_decision ? (
        <p>
          <Badge tone="done">{DECISION_LABELS[report.owner_decision.decision] ?? report.owner_decision.decision}</Badge>{' '}
          <span className="muted">
            {report.owner_decision.actor} · {formatDateTime(report.owner_decision.at)}
          </span>
        </p>
      ) : (
        <div className="actions">
          {report.owner_options.map((option) => (
            <StepButton
              key={option}
              runner={runner}
              action="a5/decision"
              body={{ decision: option }}
              confirm={
                option === 'approve_final'
                  ? '최종 승인하면 이 RFQ의 모든 단계가 잠기고, 지금 회신 글이 고정본이 됩니다. 계속할까요?'
                  : undefined
              }
            >
              {DECISION_LABELS[option] ?? option}
            </StepButton>
          ))}
        </div>
      )}
      <p className="hint">결정은 기록만 합니다. 실제 고객 발송은 주관 담당이 따로 합니다.</p>
    </>
  )
}

export function Report({ view, runner, closed }: { view: WorkflowView; runner: StepRunner; closed: boolean }) {
  const ready = view.questions.length > 0 && view.questions.every((q) => q.status === 'confirmed')
  const action =
    ready && !closed ? (
      <StepButton runner={runner} action="a5">
        {view.report ? '다시 취합' : '회신 취합 실행'}
      </StepButton>
    ) : null
  return (
    <Section title="4. 회신 취합과 결정 (A5)" action={action}>
      {view.report ? (
        <ReportBody view={view} report={view.report} runner={runner} closed={closed} />
      ) : (
        <p className="muted">
          {ready
            ? '제출된 부서 회신을 고객 요구별로 대조합니다. 일부만 회신해도 중간 결과를 볼 수 있습니다.'
            : '배정이 확정되면 실행할 수 있습니다.'}
        </p>
      )}
      {(view.previous_reports?.length ?? 0) > 0 && <p className="hint">이전 취합 결과 {view.previous_reports!.length}건이 기록돼 있습니다.</p>}
    </Section>
  )
}
