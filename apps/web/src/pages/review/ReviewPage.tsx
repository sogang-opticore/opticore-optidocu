import { useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { ApiError } from '../../api/client'
import { getIntake, getWorkflow, runStep, type WorkflowAction } from '../../api/endpoints'
import type { WorkflowView } from '../../api/types'
import { ErrorBox } from '../../components/ErrorBox'
import { StageSteps } from '../../components/StageSteps'
import { formatDateTime } from '../../lib/format'
import { useLoad } from '../../lib/useLoad'
import { ACTION_PROGRESS } from '../../lib/workflow'
import { useMe } from '../../sessionContext'
import { Assignment } from './Assignment'
import { History } from './History'
import { Replies } from './Replies'
import { Report } from './Report'
import { Requirements, SourceWarnings } from './Requirements'
import type { StepRunner } from './common'

/** The state with the higher revision: a command result or a fresh read after a conflict. */
const newest = (a: WorkflowView | null | undefined, b: WorkflowView | null | undefined) =>
  !a ? b : !b ? a : a.revision >= b.revision ? a : b

export function ReviewPage() {
  const { id = '' } = useParams()
  const me = useMe()
  const intake = useLoad(() => getIntake(id), id)
  const loaded = useLoad(() => getWorkflow(id), id)
  const [result, setResult] = useState<WorkflowView | null>(null)
  const [busy, setBusy] = useState<WorkflowAction | null>(null)
  const [error, setError] = useState<unknown>(null)
  const view = newest(result, loaded.data)

  async function run(action: WorkflowAction, body: Record<string, unknown> = {}) {
    if (!view) return false
    setBusy(action)
    setError(null)
    try {
      setResult(await runStep(id, action, view.revision, body))
      return true
    } catch (reason) {
      setError(reason)
      // Someone else moved the workflow on, or the step does not fit the current state: show the latest state.
      if (reason instanceof ApiError && reason.code === 'workflow_conflict') loaded.reload()
      return false
    } finally {
      setBusy(null)
    }
  }
  const runner: StepRunner = { busy, run }

  if (loaded.error) return <ErrorBox error={loaded.error} onRetry={loaded.reload} />
  if (view === undefined || !intake.data) return <p className="muted">불러오는 중…</p>
  if (view === null)
    return (
      <p>
        아직 검토를 시작하지 않았습니다. <Link to={`/rfqs/${id}`}>RFQ 상세</Link>에서 시작하세요.
      </p>
    )

  const owner = view.owner !== undefined
  const scope = me.scopes.find((s) => s.company === view.company && s.division === view.division)
  const decision = view.report?.owner_decision?.decision
  const closed = decision === 'approve_final'

  return (
    <section>
      <p>
        <Link to={`/rfqs/${id}`}>← RFQ 상세</Link>
      </p>
      <div className="page-head">
        <div>
          <h1>
            {intake.data.customer ?? '고객 미기재'}
            {intake.data.customer_request_id && <span className="muted"> · {intake.data.customer_request_id}</span>}
          </h1>
          <p className="muted">
            {view.company} · {view.division} · revision {view.revision} · 마지막 변경 {formatDateTime(view.updated_at)}
            {owner ? ' · 주관 담당 화면' : ` · ${scope?.my_departments.join(', ') ?? ''} 화면`}
          </p>
        </div>
        <button type="button" className="button-ghost" onClick={loaded.reload} disabled={busy !== null || loaded.loading}>
          새로고침
        </button>
      </div>
      <StageSteps stage={view.stage} closed={closed} />

      {busy && (
        <div className="notice busy" role="status">
          {ACTION_PROGRESS[busy]}… 모델을 부르는 단계는 수십 초가 걸릴 수 있습니다. 창을 닫아도 서버 작업은 계속됩니다.
        </div>
      )}
      <ErrorBox error={error} />
      {closed && <div className="notice notice-done">최종 승인된 RFQ입니다. 이제 내용을 볼 수만 있습니다.</div>}

      {owner ? (
        <>
          <SourceWarnings view={view} intake={intake.data} />
          <Requirements view={view} runner={runner} owner />
          <Assignment view={view} runner={runner} departments={scope?.departments ?? []} />
          <Replies view={view} runner={runner} owner myDepartments={[]} />
          <Report view={view} runner={runner} closed={closed} />
          <History view={view} />
        </>
      ) : (
        <>
          <Replies view={view} runner={runner} owner={false} myDepartments={scope?.my_departments ?? []} />
          <Requirements view={view} runner={runner} owner={false} />
        </>
      )}
    </section>
  )
}
