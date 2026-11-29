import type { WorkflowView } from '../../api/types'
import { formatDateTime } from '../../lib/format'
import { traceSummary } from '../../lib/workflow'
import { Citations, Section } from './common'

export function History({ view }: { view: WorkflowView }) {
  const events = view.events ?? []
  const trace = traceSummary(view.trace)
  return (
    <Section title="진행 기록">
      <p className="muted">
        모델 호출 {trace.calls}회{trace.failed ? ` (실패 ${trace.failed})` : ''} · 토큰 {trace.tokens.toLocaleString('ko-KR')} · 모델
        시간 {trace.seconds}초
      </p>
      {Boolean(view.a2_reviews?.length) && (
        <details>
          <summary>A2 원문 판정 {view.a2_reviews?.length}건</summary>
          <ul>
            {view.a2_reviews?.map((r) => (
              <li key={r.revision}>
                <strong>{r.decision === 'covered' ? `기존 요구에 반영 · ${r.requirement_id}` : '도면 참고 기재'}</strong>
                <span> · {r.actor} · revision {r.revision}</span>
                <p>{r.rationale}</p>
                <Citations citations={[r.citation]} />
              </li>
            ))}
          </ul>
        </details>
      )}
      {events.length > 0 && (
        <details>
          <summary className="muted">단계 기록 {events.length}건</summary>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>revision</th>
                  <th>단계</th>
                  <th>실행자</th>
                  <th>시각</th>
                </tr>
              </thead>
              <tbody>
                {[...events].reverse().map((e) => (
                  <tr key={e.revision}>
                    <td>{e.revision}</td>
                    <td>
                      <code>{e.action}</code>
                    </td>
                    <td>{e.actor}</td>
                    <td>{formatDateTime(e.at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      )}
    </Section>
  )
}
