import { useState } from 'react'
import type { Submission, WorkflowView } from '../../api/types'
import { formatDateTime } from '../../lib/format'
import {
  assigned,
  BASIS_LABELS,
  excerpt,
  POINT_LABELS,
  replyTasks,
  sourceLabel,
  type ReplyTask,
} from '../../lib/workflow'
import { Badge, InquiryContacts, Section, SourceLine, StepButton, type StepRunner } from './common'

function SubmissionCard({ submission, sources }: { submission: Submission; sources?: Map<string, string> }) {
  return (
    <div className="submission">
      <div className="item-head">
        <Badge tone={submission.answer_status === 'answered' ? 'done' : 'warn'}>
          {submission.answer_status === 'answered' ? '답변' : '추가 확인 필요'}
        </Badge>
        <span className="muted">
          {submission.submitted_by} · {formatDateTime(submission.submitted_at)}
          {submission.target_point_ids && ` · ${submission.target_point_ids.join(', ')}`}
        </span>
      </div>
      <p className="prewrap">{submission.answer}</p>
      {submission.selected_sources.length > 0 && (
        <p className="muted">
          근거:{' '}
          {submission.selected_sources
            .map((s) => `${sources?.get(s.source_id) ?? s.source_id} (${s.use_label})`)
            .join(' · ')}
        </p>
      )}
    </div>
  )
}

function DraftEditor({ task, runner }: { task: ReplyTask; runner: StepRunner }) {
  const draft = task.draft!
  const cited = new Set(draft.statements.flatMap((s) => s.citations.map((c) => c.source_id)))
  const [answer, setAnswer] = useState(draft.draft_text)
  const [status, setStatus] = useState<'answered' | 'needs_clarification'>('answered')
  const [evidence, setEvidence] = useState<string[]>(
    draft.sources.filter((s) => cited.has(s.source_id)).map((s) => s.source_id),
  )
  const byId = new Map(draft.sources.map((s) => [s.source_id, s]))
  const body = {
    question_id: task.question.question_id,
    department: task.department,
    ...(draft.point_id ? { point_id: draft.point_id } : {}),
    answer,
    status,
    evidence_ids: evidence,
  }

  return (
    <div className="split">
      <div className="form">
        {draft.statements.length > 0 && (
          <div>
            <h3>초안 문장과 인용</h3>
            <ul className="stack">
              {draft.statements.map((s, i) => (
                <li key={i} className="statement">
                  <Badge tone={s.basis === 'precedent' ? 'neutral' : 'active'}>{BASIS_LABELS[s.basis]}</Badge> {s.text}
                  {s.citations.map((c, j) => (
                    <blockquote key={j}>
                      {c.quote}
                      <span className="muted">
                        {' '}
                        — {byId.get(c.source_id) ? <SourceLine source={byId.get(c.source_id)!} /> : c.source_id}
                      </span>
                    </blockquote>
                  ))}
                </li>
              ))}
            </ul>
          </div>
        )}
        {draft.open_questions.length > 0 && (
          <div className="notice notice-warn">
            <div>
              <strong>확인할 것</strong>
              <ul>
                {draft.open_questions.map((q) => (
                  <li key={q}>{q}</li>
                ))}
              </ul>
            </div>
          </div>
        )}
        <label>
          회신 본문 <span className="hint">초안을 고쳐서 제출합니다. 제출한 글이 그대로 취합됩니다.</span>
          <textarea rows={10} value={answer} onChange={(e) => setAnswer(e.target.value)} />
        </label>
        <div className="checks">
          <label className="check">
            <input type="radio" checked={status === 'answered'} onChange={() => setStatus('answered')} />
            답변 완료
          </label>
          <label className="check">
            <input
              type="radio"
              checked={status === 'needs_clarification'}
              onChange={() => setStatus('needs_clarification')}
            />
            추가 확인 필요
          </label>
        </div>
        <div className="actions">
          <StepButton runner={runner} action="a4/submit" body={body} disabled={!answer.trim()}>
            회신 제출
          </StepButton>
        </div>
      </div>
      <div>
        <h3>근거 자료 ({draft.sources.length})</h3>
        <p className="hint">제출할 때 근거로 남길 자료를 고릅니다.</p>
        <ul className="stack">
          {draft.sources.map((s) => (
            <li key={s.source_id} className="source">
              <label className="check">
                <input
                  type="checkbox"
                  checked={evidence.includes(s.source_id)}
                  onChange={(e) =>
                    setEvidence((list) =>
                      e.target.checked ? [...list, s.source_id] : list.filter((id) => id !== s.source_id),
                    )
                  }
                />
                <SourceLine source={s} />
              </label>
              {s.rfq_named_reference && s.current_use === 'reference_only' ? (
                <div>
                  <strong>RFQ 지정 기준서 원문 · 부서 검토용</strong>
                  <p>{s.text}</p>
                  <p className="hint">이번 품번의 적용 및 충족 여부는 담당 부서 확인이 필요합니다.</p>
                </div>
              ) : s.text && <p className="muted small">{excerpt(s.text, 200)}</p>}
              {s.current_use === 'reference_only' && !s.rfq_named_reference && (
                <p className="hint">적용 범위가 확인되지 않아 초안 작성에는 쓰지 않았습니다.</p>
              )}
            </li>
          ))}
        </ul>
      </div>
    </div>
  )
}

function TaskCard({
  task,
  runner,
  canAct,
  sources,
}: {
  task: ReplyTask
  runner: StepRunner
  canAct: boolean
  sources: Map<string, string>
}) {
  const open = task.requeries.filter((r) => r.status === 'open')
  const done = task.pending.length === 0
  // Work in progress stays open; everything else starts as a one-line summary.
  const [expanded] = useState(() => !done && (task.draft !== undefined || open.length > 0))
  return (
    <li>
      <details className="toggle" open={expanded}>
        <summary>
          <code>{task.question.question_id}</code>
          <strong>{task.department}</strong>
          {done ? (
            <Badge tone="done">제출 완료</Badge>
          ) : task.draft ? (
            <Badge tone="active">초안 있음</Badge>
          ) : (
            <Badge>회신 전</Badge>
          )}
          {open.length > 0 && <Badge tone="warn">재질의 {open.length}</Badge>}
          <span className="summary-text">{task.question.question}</span>
        </summary>
        <div className="toggle-body">
          <p className="prewrap">{task.question.question}</p>
          <ul className="points">
            {task.points.map((p) => (
              <li key={p.point_id}>
                <code>{p.point_id}</code>{' '}
                <Badge tone={p.kind === 'customer' ? 'active' : 'neutral'}>{POINT_LABELS[p.kind]}</Badge> {p.text}{' '}
                  <InquiryContacts point={p} />
                {task.pending.includes(p) ? (
                  <span className="muted">— 회신 전</span>
                ) : (
                  <span className="muted">— 제출됨</span>
                )}
              </li>
            ))}
          </ul>
          {open.map((r, i) => (
            <div key={i} className="notice notice-warn">
              <span>
                <strong>주관 담당 재질의</strong> {r.point_id && <code>{r.point_id}</code>} {r.message}
              </span>
            </div>
          ))}
          {task.submissions.map((s, i) => (
            <SubmissionCard key={i} submission={s} sources={sources} />
          ))}
          {canAct && !done && task.draft && (
            <DraftEditor key={`${task.draft.question}-${task.draft.point_id}`} task={task} runner={runner} />
          )}
          {canAct && !done && !task.draft && (
            <div className="actions">
              <StepButton
                runner={runner}
                action="a4/draft"
                body={{
                  question_id: task.question.question_id,
                  department: task.department,
                  ...(task.draftPoint ? { point_id: task.draftPoint } : {}),
                }}
              >
                초안 만들기{task.draftPoint ? ` (${task.draftPoint})` : ''}
              </StepButton>
            </div>
          )}
        </div>
      </details>
    </li>
  )
}

/** Owners can follow every department; membership determines which replies they can submit. */
export function Replies({
  view,
  runner,
  owner,
  myDepartments,
}: {
  view: WorkflowView
  runner: StepRunner
  owner: boolean
  myDepartments: string[]
}) {
  const confirmed = view.questions.some((q) => q.status === 'confirmed')
  const everyone = [...new Set(view.questions.flatMap((q) => assigned(q)))]
  const tasks = replyTasks(view, owner ? everyone : myDepartments)
  const done = tasks.filter((t) => !t.pending.length).length
  const closed = view.report?.owner_decision?.decision === 'approve_final'
  // Submissions keep only source IDs; their labels come from the drafts they were chosen from.
  const sources = new Map(view.drafts.flatMap((d) => d.sources.map((s) => [s.source_id, sourceLabel(s)] as const)))
  return (
    <Section title={owner ? '3. 부서 회신 (A4)' : '내 부서 회신'}>
      {!confirmed ? (
        <p className="muted">배정이 확정되면 부서별로 근거가 붙은 회신 초안을 만들고 제출합니다.</p>
      ) : !tasks.length ? (
        <p className="muted">이 RFQ에서 내 부서에 배정된 검토 항목이 없습니다.</p>
      ) : (
        <>
          <p className="muted">
            제출 완료 {done} / {tasks.length}
            {owner && !myDepartments.length && ' · 부서 담당자가 로그인해서 초안을 만들고 제출합니다.'}
          </p>
          <ul className="stack">
            {tasks.map((t) => (
              <TaskCard
                key={`${t.question.question_id}-${t.department}`}
                task={t}
                runner={runner}
                canAct={!closed && myDepartments.includes(t.department)}
                sources={sources}
              />
            ))}
          </ul>
        </>
      )}
    </Section>
  )
}
