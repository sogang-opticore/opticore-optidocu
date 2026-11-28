import type { Intake, WorkflowView } from '../../api/types'
import { KIND_LABELS } from '../../lib/workflow'
import { Badge, Citations, Section, StepButton, type StepRunner } from './common'

const WARNING_LABELS: Record<string, string> = {
  drawing_requires_manual_read: '도면에서 글을 읽지 못했습니다. 사람이 직접 확인해야 합니다.',
  no_text: '글을 읽지 못한 문서입니다.',
  no_text_layer: '글 층이 없는 쪽(스캔)이 있습니다.',
  xlsx_limit_exceeded: 'Excel 변환 한도를 넘었습니다.',
  docx_limit_exceeded: 'Word 변환 한도를 넘었습니다.',
  unreadable: '파일을 읽지 못했습니다.',
}

export function SourceWarnings({ view, intake }: { view: WorkflowView; intake: Intake }) {
  if (!view.warnings?.length) return null
  const names = new Map(intake.documents.map((d) => [d.id, d.filename]))
  return (
    <div className="notice notice-warn" role="status">
      <div>
        <strong>원문 확인 필요</strong> — 이 경고가 있으면 A5 결과는 항상 중간 회신이 됩니다.
        <ul>
          {view.warnings.map((w, i) => {
            const code = w.reason ?? w.code ?? ''
            if (code === 'a2_pending_review') {
              return (
                <li key={i}>
                  <strong>A2 검토 대기</strong> · {w.filename ?? '출처 미확인'}
                  <p>{w.text}</p>
                  <p>{w.detail}</p>
                  {w.proposed_citation?.quote && <blockquote>{w.proposed_citation.quote}</blockquote>}
                </li>
              )
            }
            return (
              <li key={i}>
                {names.get(w.document_id ?? '') ?? w.document_id}: {WARNING_LABELS[code] ?? w.detail ?? code}
              </li>
            )
          })}
        </ul>
      </div>
    </div>
  )
}

export function Requirements({ view, runner, owner }: { view: WorkflowView; runner: StepRunner; owner: boolean }) {
  const rows = view.requirements
  const replies = rows.filter((r) => r.response_required ?? r.kind !== 'source_condition').length
  const conflicts = rows.filter((r) => r.conflict_ids.length).length
  const action =
    owner && view.stage === 'A1' ? (
      <StepButton runner={runner} action="a2">
        요구 추출 실행
      </StepButton>
    ) : null

  return (
    <Section title="1. 고객 요구 (A2)" action={action}>
      {!rows.length ? (
        <p className="muted">
          {view.stage === 'A1'
            ? '원문에서 고객 요구를 추출하면 여기에 인용과 함께 표시됩니다.'
            : '배정된 요구가 없습니다.'}
        </p>
      ) : (
        <>
          <p className="muted">
            요구 {rows.length}건 · 회신 필요 {replies}건{conflicts ? ` · 원문 상충 ${conflicts}건` : ''}
          </p>
          <ul className="stack">
            {rows.map((r) => (
              <li key={r.requirement_id} className="item">
                <div className="item-head">
                  <code>{r.requirement_id}</code>
                  <Badge tone={r.kind === 'source_condition' ? 'neutral' : 'active'}>
                    {KIND_LABELS[r.kind] ?? r.kind}
                  </Badge>
                  {(r.response_required ?? r.kind !== 'source_condition') ? (
                    <Badge tone="active">회신 필요</Badge>
                  ) : (
                    <Badge>참고</Badge>
                  )}
                  {r.conflict_ids.length > 0 && <Badge tone="review">상충: {r.conflict_ids.join(', ')}</Badge>}
                </div>
                <p className="prewrap">{r.text}</p>
                {r.citations.length > 0 && (
                  <details className="mini">
                    <summary>원문 인용 {r.citations.length}건</summary>
                    <Citations citations={r.citations} />
                  </details>
                )}
                {(r.drawing_review_references?.length ?? 0) > 0 && (
                  <details className="mini">
                    <summary>적용 여부를 확인할 도면 원문</summary>
                    <Citations citations={r.drawing_review_references ?? []} />
                  </details>
                )}
              </li>
            ))}
          </ul>
        </>
      )}
    </Section>
  )
}
