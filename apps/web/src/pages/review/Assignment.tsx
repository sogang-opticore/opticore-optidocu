import { useState } from 'react'
import type { PointKind, Question, WorkflowView } from '../../api/types'
import {
  assigned,
  casesUsed,
  decisionFor,
  editProblems,
  initialEdit,
  POINT_LABELS,
  excerpt,
  type QuestionEdit,
} from '../../lib/workflow'
import { Badge, InquiryContacts, Section, StepButton, type StepRunner } from './common'

function toggle(list: string[], value: string, on: boolean) {
  return on ? [...list, value] : list.filter((v) => v !== value)
}

function QuestionForm({
  question,
  edit,
  departments,
  onChange,
}: {
  question: Question
  edit: QuestionEdit
  departments: string[]
  onChange: (edit: QuestionEdit) => void
}) {
  const used = casesUsed(question)
  const team = [edit.primary, ...edit.support].filter(Boolean)
  const problems = editProblems(question, edit)
  const setPoint = (id: string, patch: Partial<QuestionEdit['points'][string]>) =>
    onChange({ ...edit, points: { ...edit.points, [id]: { ...edit.points[id], ...patch } } })

  return (
    <li>
      <details className="toggle">
        <summary>
          <code>{question.question_id}</code>
          {edit.primary ? <Badge tone="active">{edit.primary}</Badge> : <Badge tone="warn">주관 미정</Badge>}
          <span className="summary-text">{edit.question}</span>
          <span className="muted small">항목 {question.review_points.length}</span>
          {problems.length > 0 && <Badge tone="warn">확인 {problems.length}</Badge>}
        </summary>
        <div className="toggle-body">
          <span className="muted">대표 요구 {question.requirement_id}</span>
          <label>
            검토 질문
            <textarea
              rows={2}
              value={edit.question}
              onChange={(e) => onChange({ ...edit, question: e.target.value })}
            />
          </label>

          <div className="suggestion">
            <strong>AI 제안</strong>{' '}
            {question.primary_department ? (
              <>
                주관 {question.primary_department}
                {question.support_departments.length > 0 && ` · 협조 ${question.support_departments.join(', ')}`}
              </>
            ) : (
              <Badge tone="warn">근거 부족 — 사람이 지정</Badge>
            )}
            {!!question.conditional_support_departments?.length && (
            <p>조건 충족 시 협조 · {question.conditional_support_departments.join(', ')}</p>
          )}
          {question.rationale && <p className="prewrap muted">{question.rationale}</p>}
            {used.length > 0 && (
              <ul className="cases">
                {used.map((c) => (
                  <li key={c.evidence_id}>
                    <code>{c.case_id}</code> {c.department && <span className="muted">{c.department}</span>}{' '}
                    {excerpt(c.text, 140)}
                  </li>
                ))}
              </ul>
            )}
            {(question.retrieved_cases?.length ?? 0) > used.length && (
              <details>
                <summary className="muted">검색된 사례 전체 {question.retrieved_cases!.length}건</summary>
                <ul className="cases">
                  {question.retrieved_cases!.map((c) => (
                    <li key={c.evidence_id}>
                      <code>{c.case_id}</code> {excerpt(c.text, 140)}
                    </li>
                  ))}
                </ul>
              </details>
            )}
          </div>

          <div className="grid-2">
            <label>
              주관 부서
              <select
                value={edit.primary}
                onChange={(e) => {
                  const primary = e.target.value
                  // Points nobody answers yet (the model proposed no department) go to the chosen primary department.
                  const points = Object.fromEntries(
                    Object.entries(edit.points).map(([id, p]) => [
                      id,
                      p.responsible.length || !primary ? p : { ...p, responsible: [primary] },
                    ]),
                  )
                  onChange({ ...edit, primary, support: edit.support.filter((d) => d !== primary), points })
                }}
              >
                <option value="">선택</option>
                {departments.map((d) => (
                  <option key={d} value={d}>
                    {d}
                  </option>
                ))}
              </select>
            </label>
            <fieldset>
              <legend>협조 부서</legend>
              {departments
                .filter((d) => d !== edit.primary)
                .map((d) => (
                  <label key={d} className="check">
                    <input
                      type="checkbox"
                      checked={edit.support.includes(d)}
                      onChange={(e) => onChange({ ...edit, support: toggle(edit.support, d, e.target.checked) })}
                    />
                    {d}
                  </label>
                ))}
            </fieldset>
          </div>

          <ul className="stack">
            {question.review_points.map((point) => {
              const change = edit.points[point.point_id]
              const customer = point.kind === 'customer'
              return (
                <li key={point.point_id} className="point">
                  <div className="item-head">
                    <code>{point.point_id}</code>
                    {customer ? (
                      <Badge tone="active">{POINT_LABELS.customer}</Badge>
                    ) : (
                      <select
                        value={change.kind}
                        onChange={(e) => setPoint(point.point_id, { kind: e.target.value as PointKind })}
                      >
                        <option value="prerequisite">{POINT_LABELS.prerequisite}</option>
                        <option value="advisory">{POINT_LABELS.advisory}</option>
                      </select>
                    )}
                    <span className="muted">요구 {point.requirement_id}</span>
                  </div>
                  <InquiryContacts point={point} />
                  {customer ? (
                    <p className="prewrap">{point.text}</p>
                  ) : (
                    <textarea
                      rows={2}
                      value={change.text}
                      onChange={(e) => setPoint(point.point_id, { text: e.target.value })}
                    />
                  )}
                  <label>
                    이유
                    <input
                      value={change.reason}
                      disabled={customer}
                      onChange={(e) => setPoint(point.point_id, { reason: e.target.value })}
                    />
                  </label>
                  <div className="checks">
                    <span className="muted">담당</span>
                    {team.map((d) => (
                      <label key={d} className="check">
                        <input
                          type="checkbox"
                          checked={change.responsible.includes(d)}
                          onChange={(e) =>
                            setPoint(point.point_id, { responsible: toggle(change.responsible, d, e.target.checked) })
                          }
                        />
                        {d}
                      </label>
                    ))}
                  </div>
                </li>
              )
            })}
          </ul>
        </div>
      </details>
    </li>
  )
}

function ConfirmForm({ view, runner, departments }: { view: WorkflowView; runner: StepRunner; departments: string[] }) {
  const [edits, setEdits] = useState<Record<string, QuestionEdit>>(() =>
    Object.fromEntries(view.questions.map((q) => [q.question_id, initialEdit(q)])),
  )
  const problems = view.questions.flatMap((q) => editProblems(q, edits[q.question_id]))
  const decisions = view.questions.map((q) => decisionFor(q, edits[q.question_id]))

  return (
    <>
      <p className="muted">
        모든 질문의 주관 부서를 정해야 한 번에 확정됩니다. 고객 요구 항목의 문장은 바꿀 수 없고, 내부 항목을 바꾸면
        이유가 필요합니다.
      </p>
      <ul className="stack">
        {view.questions.map((q) => (
          <QuestionForm
            key={q.question_id}
            question={q}
            edit={edits[q.question_id]}
            departments={departments}
            onChange={(edit) => setEdits((all) => ({ ...all, [q.question_id]: edit }))}
          />
        ))}
      </ul>
      {problems.length > 0 && (
        <ul className="notice notice-warn">
          {problems.map((p) => (
            <li key={p}>{p}</li>
          ))}
        </ul>
      )}
      <div className="actions">
        <StepButton runner={runner} action="a3/confirm" body={{ decisions }} disabled={problems.length > 0}>
          배정 확정
        </StepButton>
      </div>
    </>
  )
}

function Confirmed({ questions }: { questions: Question[] }) {
  return (
    <ul className="stack">
      {questions.map((q) => (
        <li key={q.question_id}>
          <details className="toggle">
            <summary>
              <code>{q.question_id}</code>
              <Badge tone="done">확정</Badge>
              <Badge tone="active">{q.primary_department}</Badge>
              <span className="summary-text">{q.question}</span>
              <span className="muted small">항목 {q.review_points.length}</span>
            </summary>
            <div className="toggle-body">
              <p className="muted">
                주관 <strong>{q.primary_department}</strong>
                {q.support_departments.length > 0 && ` · 협조 ${q.support_departments.join(', ')}`}
              </p>
              {!!q.conditional_support_departments?.length && (
                <p className="muted">조건 충족 시 협조 · {q.conditional_support_departments.join(', ')}</p>
              )}
              <p className="prewrap">{q.question}</p>
              <ul className="points">
                {q.review_points.map((p) => (
                  <li key={p.point_id}>
                    <code>{p.point_id}</code>{' '}
                    <Badge tone={p.kind === 'customer' ? 'active' : 'neutral'}>{POINT_LABELS[p.kind]}</Badge> {p.text}{' '}
                  <InquiryContacts point={p} />
                    <span className="muted">— {(p.responsible_departments ?? assigned(q)).join(', ')}</span>
                  </li>
                ))}
              </ul>
            </div>
          </details>
        </li>
      ))}
    </ul>
  )
}

export function Assignment({
  view,
  runner,
  departments,
}: {
  view: WorkflowView
  runner: StepRunner
  departments: string[]
}) {
  const action =
    view.stage === 'A2' ? (
      <StepButton runner={runner} action="a3/propose">
        배정 제안 받기
      </StepButton>
    ) : null
  let body
  if (view.stage === 'A1' || view.stage === 'A2')
    body = <p className="muted">요구마다 검토 질문을 만들고 과거 사례로 주관·협조 부서를 제안합니다.</p>
  else if (view.stage === 'A3.proposed') body = <ConfirmForm view={view} runner={runner} departments={departments} />
  else body = <Confirmed questions={view.questions} />
  return (
    <Section title="2. 부서 배정 (A3)" action={action}>
      {body}
    </Section>
  )
}
