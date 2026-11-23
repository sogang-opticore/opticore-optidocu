import { useState } from 'react'
import type { Report as ReportData, RequeryTarget, WorkflowView } from '../../api/types'
import { formatDateTime } from '../../lib/format'
import { DECISION_LABELS, ITEM_LABELS, REVIEWER_LABELS } from '../../lib/workflow'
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

function ReportBody({ report, runner, closed }: { report: ReportData; runner: StepRunner; closed: boolean }) {
  const [copied, setCopied] = useState(false)
  const items = report.customer_items
  const reviewers = new Map((report.review_points ?? []).map((p) => [p.point_id, p]))
  return (
    <>
      <div className="item-head">
        <Badge tone={report.status === 'ready_for_review' ? 'done' : 'review'}>
          {report.status === 'ready_for_review' ? '최종 검토 가능' : '중간 회신'}
        </Badge>
        {report.generated_revision !== undefined && <span className="muted">revision {report.generated_revision} 기준</span>}
      </div>

      {!items && (
        <div className="notice notice-warn">
          이전 형식의 결과입니다. 고객 요구별 완결성을 확인하려면 회신 취합을 다시 실행하세요.
        </div>
      )}

      {items && (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>요구</th>
                <th>상태</th>
                <th>내용 · 회신에 넣은 문장</th>
                <th>부서 응답</th>
              </tr>
            </thead>
            <tbody>
              {items.map((item) => {
                const [label, tone] = ITEM_LABELS[item.status] ?? [item.status, 'neutral']
                return (
                  <tr key={item.requirement_id}>
                    <td>
                      <code>{item.requirement_id}</code>
                    </td>
                    <td>
                      <Badge tone={tone}>{label}</Badge>
                    </td>
                    <td className="wrap">
                      <div>{item.text}</div>
                      {item.released_claims.map((c) => (
                        <div key={c.claim_id} className="claim">
                          “{c.text}” <span className="muted">— {c.department}</span>
                        </div>
                      ))}
                    </td>
                    <td className="wrap">
                      {item.point_ids.map((id) =>
                        (reviewers.get(id)?.reviewers ?? []).map((r) => (
                          <div key={`${id}-${r.department}`} className="small">
                            {r.department} <span className="muted">{REVIEWER_LABELS[r.status] ?? r.status}</span>
                          </div>
                        )),
                      )}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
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

      {!closed && (report.requery_targets?.length ?? 0) > 0 && (
        <>
          <h3>재질의할 항목</h3>
          <ul className="stack">
            {report.requery_targets!.map((t) => (
              <RequeryRow key={`${t.point_id}-${t.department}`} target={t} runner={runner} />
            ))}
          </ul>
        </>
      )}

      <h3>고객 회신 초안</h3>
      <pre className="draft">{report.customer_draft}</pre>
      <div className="actions">
        <button
          type="button"
          className="button-ghost button-small"
          onClick={() =>
            navigator.clipboard?.writeText(report.customer_draft).then(
              () => setCopied(true),
              () => setCopied(false),
            )
          }
        >
          {copied ? '복사했습니다' : '초안 복사'}
        </button>
      </div>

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
              confirm={option === 'approve_final' ? '최종 승인하면 이 RFQ의 모든 단계가 잠깁니다. 계속할까요?' : undefined}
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
        <ReportBody report={view.report} runner={runner} closed={closed} />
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
