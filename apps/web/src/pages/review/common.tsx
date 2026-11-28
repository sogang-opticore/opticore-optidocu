import type { ReactNode } from 'react'
import type { WorkflowAction } from '../../api/endpoints'
import type { Citation, DraftSource, ReviewPoint, SourceOrigin } from '../../api/types'
import { originLabel, sourceLabel } from '../../lib/workflow'

export interface StepRunner {
  busy: WorkflowAction | null
  run: (action: WorkflowAction, body?: Record<string, unknown>) => Promise<boolean>
}

export function Badge({ tone = 'neutral', children }: { tone?: string; children: ReactNode }) {
  return <span className={`badge badge-${tone}`}>{children}</span>
}

export function Section({ title, action, children }: { title: string; action?: ReactNode; children: ReactNode }) {
  return (
    <section className="card">
      <div className="section-head">
        <h2>{title}</h2>
        {action}
      </div>
      {children}
    </section>
  )
}

export function StepButton({
  runner,
  action,
  body,
  disabled,
  children,
  confirm,
}: {
  runner: StepRunner
  action: WorkflowAction
  body?: Record<string, unknown>
  disabled?: boolean
  children: ReactNode
  confirm?: string
}) {
  return (
    <button
      type="button"
      disabled={disabled || runner.busy !== null}
      onClick={() => {
        if (confirm && !window.confirm(confirm)) return
        void runner.run(action, body)
      }}
    >
      {runner.busy === action ? '실행 중…' : children}
    </button>
  )
}

export function Origins({ origins }: { origins?: SourceOrigin[] }) {
  if (!origins?.length) return null
  return <span className="muted">{origins.map(originLabel).join(', ')}</span>
}

export function Citations({ citations }: { citations: Citation[] }) {
  if (!citations.length) return null
  return (
    <ul className="citations">
      {citations.map((c, i) => (
        <li key={`${c.chunk_id}-${i}`}>
          <blockquote>{c.quote}</blockquote>
          <span className="muted">
            {c.filename}
            {c.origins?.length ? ' · ' : ''}
          </span>
          <Origins origins={c.origins} />
        </li>
      ))}
    </ul>
  )
}

export function SourceLine({ source }: { source: DraftSource }) {
  const tone = source.use_label === '이번 회신의 근거' ? 'active' : 'neutral'
  return (
    <span className="source-line">
      {source.use_label && <Badge tone={tone}>{source.use_label}</Badge>}
      <span>{sourceLabel(source)}</span>
    </span>
  )
}

export function InquiryContacts({ point }: { point: ReviewPoint }) {
  const contacts = point.customer_inquiry_contacts
  if (!contacts?.length) return null
  return (
    <details>
      <summary>고객 지정 질의처 · {[...new Set(contacts.flatMap((c) => c.departments))].join(' · ')}</summary>
      <Citations citations={contacts} />
    </details>
  )
}
