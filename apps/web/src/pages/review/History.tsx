import type { WorkflowView } from '../../api/types'
import { formatDateTime } from '../../lib/format'
import { traceSummary } from '../../lib/workflow'
import { Section } from './common'

export function History({ view }: { view: WorkflowView }) {
  const events = view.events ?? []
  const trace = traceSummary(view.trace)
  return (
    <Section title="진행 기록">
      <p className="muted">
        모델 호출 {trace.calls}회{trace.failed ? ` (실패 ${trace.failed})` : ''} · 토큰 {trace.tokens.toLocaleString('ko-KR')} · 모델
        시간 {trace.seconds}초
      </p>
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
