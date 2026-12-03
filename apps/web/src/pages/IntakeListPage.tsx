import { useState } from 'react'
import { Link } from 'react-router-dom'
import { listIntakes, listWorkflows } from '../api/endpoints'
import { ErrorBox } from '../components/ErrorBox'
import { Icon } from '../components/Icon'
import { StageBadge } from '../components/StageBadge'
import { formatDateTime, intakeRows, isOwner, type IntakeRow } from '../lib/format'
import { daysLeft, dday, dueRows, filterRows, nextStep, openRows, type ListFilter } from '../lib/home'
import { useLoad } from '../lib/useLoad'
import { useMe } from '../sessionContext'

const SHOWN = 6

function pendingText(row: IntakeRow): string {
  const pending = row.workflow?.pending_replies ?? []
  if (!row.workflow || row.workflow.closed) return '—'
  if (!pending.length) return '없음'
  const requeries = pending.filter((p) => p.requery_open).length
  return requeries ? `${pending.length}건 (재질의 ${requeries})` : `${pending.length}건`
}

const nameOf = (row: IntakeRow) => row.intake.customer_request_id ?? `접수 ${row.intake.id.slice(0, 8)}`
const fromOf = (row: IntakeRow) =>
  [row.intake.customer ?? '고객 미기재', row.intake.customer_request_rev && `개정 ${row.intake.customer_request_rev}`].filter(Boolean).join(' · ')

function InProgress({ rows, owner }: { rows: IntakeRow[]; owner: boolean }) {
  const open = openRows(rows, owner)
  return (
    <section className="card home-card" aria-labelledby="home-open">
      <header className="home-head">
        <Icon name="layers" />
        <h2 id="home-open">진행 중</h2>
        <strong className="home-num">{open.length}건</strong>
      </header>
      {open.length === 0 ? (
        <p className="home-none">진행 중인 RFQ가 없습니다.</p>
      ) : (
        <ul className="home-list">
          {open.slice(0, SHOWN).map((row) => {
            const step = nextStep(row, owner)
            return (
              <li key={row.intake.id}>
                <Link className="home-row" to={`/rfqs/${row.intake.id}`}>
                  <span className="home-main">
                    <strong>{nameOf(row)}</strong>
                    <small>{fromOf(row)}</small>
                  </span>
                  <StageBadge workflow={row.workflow} />
                  <span className={step.mine ? 'home-next is-mine' : 'home-next'}>
                    {step.mine && <em>내 차례</em>}
                    {step.text}
                  </span>
                  <Icon name="next" />
                </Link>
              </li>
            )
          })}
        </ul>
      )}
      {open.length > SHOWN && <p className="hint">{open.length - SHOWN}건은 아래 목록의 「진행 중」에 있습니다.</p>}
    </section>
  )
}

function DueSoon({ rows }: { rows: IntakeRow[] }) {
  const [now] = useState(() => new Date())
  const due = dueRows(rows, now)
  return (
    <section className="card home-card" aria-labelledby="home-due">
      <header className="home-head">
        <Icon name="clock" />
        <h2 id="home-due">기한이 가까운 것</h2>
        <small className="muted">회신 기한 순</small>
      </header>
      {due.length === 0 ? (
        <p className="home-none">
          회신 기한을 적은 진행 중 RFQ가 없습니다.
          <span className="hint">기한은 RFQ를 접수할 때나 RFQ 상세에서 적습니다.</span>
        </p>
      ) : (
        <ul className="home-list">
          {due.slice(0, SHOWN).map(({ row, days }) => (
            <li key={row.intake.id}>
              <Link className="home-row due-row" to={`/rfqs/${row.intake.id}`}>
                <span className={days <= 3 ? 'due-d is-hot' : 'due-d'}>{dday(days)}</span>
                <span className="home-main">
                  <strong>{nameOf(row)}</strong>
                  <small>{fromOf(row)}</small>
                </span>
                <span className="home-next">{formatDateTime(row.intake.reply_due_at)}</span>
                <Icon name="next" />
              </Link>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

const FILTERS: { id: ListFilter; label: string }[] = [
  { id: 'all', label: '전체' },
  { id: 'mine', label: '내 차례' },
  { id: 'open', label: '진행 중' },
  { id: 'done', label: '최종 승인' },
]

export function IntakeListPage() {
  const me = useMe()
  const owner = isOwner(me)
  const [filter, setFilter] = useState<ListFilter>('all')
  const [words, setWords] = useState('')
  const [now] = useState(() => new Date())
  const load = useLoad(async () => {
    const [intakes, workflows] = await Promise.all([listIntakes(), listWorkflows()])
    return intakeRows(intakes, workflows)
  }, 'intakes')
  // Department members see only the RFQs assigned to them.
  const rows = (load.data ?? []).filter((row) => owner || row.workflow)
  const shown = filterRows(rows, filter, words, owner)

  return (
    <section>
      <div className="page-head">
        <div>
          <p className="eyebrow">{me.scopes[0] ? `${me.scopes[0].company} · ${me.scopes[0].division}` : ''}</p>
          <h1>{owner ? 'RFQ' : '내 작업'}</h1>
        </div>
        <div className="actions">
          <button type="button" className="button-ghost" onClick={load.reload} disabled={load.loading}>
            새로고침
          </button>
          {owner && (
            <Link className="button" to="/rfqs/new">
              <Icon name="plus" />새 RFQ 접수
            </Link>
          )}
        </div>
      </div>
      <ErrorBox error={load.error} onRetry={load.reload} />
      {load.loading && !load.data ? (
        <p className="muted">불러오는 중…</p>
      ) : (
        <>
          <div className="home-grid">
            <InProgress rows={rows} owner={owner} />
            <DueSoon rows={rows} />
          </div>

          <div className="list-head">
            <h2>{owner ? 'RFQ 목록' : '내 부서에 배정된 RFQ'}</h2>
            <label className="search-box">
              <Icon name="search" />
              <input
                type="search"
                value={words}
                placeholder="고객 · 요청번호 · 파일 이름"
                aria-label="RFQ 검색"
                onChange={(e) => setWords(e.target.value)}
              />
            </label>
            <div className="seg" role="group" aria-label="거르기">
              {FILTERS.map((f) => (
                <button key={f.id} type="button" aria-pressed={filter === f.id} onClick={() => setFilter(f.id)}>
                  {f.label}
                  <span>{filterRows(rows, f.id, '', owner).length}</span>
                </button>
              ))}
            </div>
          </div>
          {shown.length === 0 ? (
            <div className="card empty">
              {rows.length ? '맞는 RFQ가 없습니다.' : owner ? '접수된 RFQ가 없습니다.' : '배정된 RFQ가 없습니다.'}
            </div>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>고객 요청번호</th>
                    <th>고객</th>
                    <th>접수 시각</th>
                    <th>회신 기한</th>
                    <th>문서</th>
                    <th>진행 상태</th>
                    <th>{owner ? '남은 회신' : '내 남은 회신'}</th>
                    <th>다음 할 일</th>
                  </tr>
                </thead>
                <tbody>
                  {shown.map((row) => {
                    const step = nextStep(row, owner)
                    return (
                      <tr key={row.intake.id}>
                        <td>
                          <Link className="row-link" to={`/rfqs/${row.intake.id}`}>
                            {nameOf(row)}
                          </Link>
                          {row.intake.customer_request_rev && <span className="muted"> · 개정 {row.intake.customer_request_rev}</span>}
                        </td>
                        <td>{row.intake.customer ?? '—'}</td>
                        <td>{formatDateTime(row.intake.received_at)}</td>
                        <td>
                          {row.intake.reply_due_at ? (
                            <>
                              {formatDateTime(row.intake.reply_due_at)}
                              {!row.workflow?.closed && (
                                <span className={daysLeft(row.intake.reply_due_at, now) <= 3 ? 'due-d is-hot' : 'due-d'}>
                                  {' '}
                                  {dday(daysLeft(row.intake.reply_due_at, now))}
                                </span>
                              )}
                            </>
                          ) : (
                            '—'
                          )}
                        </td>
                        <td>{row.intake.documents.length}</td>
                        <td>
                          <StageBadge workflow={row.workflow} />
                        </td>
                        <td>{pendingText(row)}</td>
                        <td className={step.mine ? 'home-next is-mine' : 'home-next'}>
                          {step.mine && <em>내 차례</em>}
                          {row.workflow?.closed ? '—' : step.text}
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
    </section>
  )
}
