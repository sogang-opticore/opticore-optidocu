import { useState, type FormEvent } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { getIntake, getIntakeChunks, getWorkflow, listIntakes, listWorkflows, searchEvidence } from '../api/endpoints'
import type { QaChunk, WorkflowView } from '../api/types'
import { DocViewer } from '../components/DocViewer'
import { ErrorBox } from '../components/ErrorBox'
import { Icon } from '../components/Icon'
import { rfqDocs } from '../lib/evidence'
import { formatDateTime } from '../lib/format'
import {
  closedRecords,
  filterRecords,
  foundRecords,
  groupRecords,
  historyLink,
  matchRecords,
  RECORD_LABEL,
  snippetOf,
  withTab,
  yearOf,
  type HistoryGroup,
  type HistoryRecord,
  type OpenTab,
  type RecordKind,
} from '../lib/history'
import { useLoad } from '../lib/useLoad'
import { useMe } from '../sessionContext'

// 과거 이력 — 과거 업무 이력을 DB 처럼 찾고 열어 본다(11/30 회의). 끝난 RFQ 는 목록 API 로, 등록된 과거 사례 · 사내 문서는
// 검색 API(모델을 부르지 않는다)로 찾은 것만 보인다. 전체 목록 · 문서 원문 전체를 주는 API 는 아직 없어 그 자리를 표시해 둔다.

const TABS = 'optidocu-history-tabs'
const TOP = 12

function readTabs(): OpenTab[] {
  try {
    const value: unknown = JSON.parse(sessionStorage.getItem(TABS) ?? '[]')
    return Array.isArray(value) ? (value as OpenTab[]) : []
  } catch {
    return []
  }
}

const saveTabs = (tabs: OpenTab[]) => {
  try {
    sessionStorage.setItem(TABS, JSON.stringify(tabs))
  } catch {
    // Storage may be blocked; the tabs then last until the page is left.
  }
}

function Snippet({ text, words }: { text: string; words: string }) {
  return (
    <span className="snippet">
      {snippetOf(text, words).map((part, i) => (part.hit ? <mark key={i}>{part.text}</mark> : <span key={i}>{part.text}</span>))}
    </span>
  )
}

/** What was reviewed and answered, from the finished workflow. */
function Reviewed({ view }: { view: WorkflowView }) {
  const requirements = view.requirements.filter((r) => r.response_required)
  return (
    <ul className="stack">
      {requirements.map((r) => {
        const questions = view.questions.filter((q) => q.requirement_id === r.requirement_id)
        const replies = view.submissions.filter((s) => s.requirement_id === r.requirement_id)
        const departments = [...new Set(questions.flatMap((q) => [q.primary_department, ...q.support_departments]))].filter(Boolean)
        return (
          <li key={r.requirement_id} className="rec-item">
            <details>
              <summary>
                <strong>{r.text}</strong>
                <small className="muted">{departments.join(' · ') || '배정 없음'}</small>
              </summary>
              {replies.map((s, i) => (
                <p key={i}>
                  <span className="badge badge-neutral">{s.department}</span> {s.answer}
                </p>
              ))}
              {replies.length === 0 && <p className="muted">회신이 없습니다.</p>}
            </details>
          </li>
        )
      })}
    </ul>
  )
}

function RfqRecord({ id }: { id: string }) {
  const [docKey, setDocKey] = useState('')
  const load = useLoad(async () => {
    const [intake, chunks, view] = await Promise.all([getIntake(id), getIntakeChunks(id), getWorkflow(id).catch(() => null)])
    return { intake, chunks, view }
  }, `history-rfq:${id}`)
  if (!load.data) return load.error ? <ErrorBox error={load.error} onRetry={load.reload} /> : <p className="muted">불러오는 중…</p>
  const { intake, chunks, view } = load.data
  const final = view && 'report' in view ? view.report?.final_reply : null
  return (
    <div className="rec-layout">
      <DocViewer docs={rfqDocs(chunks)} tag={RECORD_LABEL.rfq} marks={[]} active={null} docKey={docKey} onDoc={setDocKey} onMark={() => {}} empty="문서가 없습니다." />
      <aside className="rec-side" aria-label="이력 정보">
        <h1>{intake.customer_request_id ?? `접수 ${intake.id.slice(0, 8)}`}</h1>
        <dl className="facts">
          <dt>종류</dt>
          <dd>{RECORD_LABEL.rfq}</dd>
          <dt>고객</dt>
          <dd>{intake.customer ?? '—'}</dd>
          <dt>접수</dt>
          <dd>{formatDateTime(intake.received_at)}</dd>
          <dt>최종 승인</dt>
          <dd>{final ? `${formatDateTime(final.at)} · ${final.approved_by}` : '승인됨'}</dd>
          <dt>문서</dt>
          <dd>{intake.documents.length}개</dd>
        </dl>
        <div className="actions">
          <Link className="button button-small" to={`/chatbot?rfq=${encodeURIComponent(id)}`}>
            <Icon name="chat" />이 RFQ로 묻기
          </Link>
          <Link className="button button-small button-ghost" to={`/rfqs/${id}/review`}>
            검토 화면
          </Link>
        </div>
        {view && (
          <>
            <h2>검토한 것</h2>
            <Reviewed view={view} />
          </>
        )}
        {final && (
          <>
            <h2>고객에게 보낸 회신</h2>
            <pre className="draft">{final.text}</pre>
          </>
        )}
      </aside>
    </div>
  )
}

function FoundRecord({ record, words }: { record: HistoryRecord; words: string }) {
  const [docKey, setDocKey] = useState('')
  return (
    <div className="rec-layout">
      <DocViewer docs={record.docs} tag={RECORD_LABEL[record.kind]} marks={[]} active={null} docKey={docKey} onDoc={setDocKey} onMark={() => {}} empty="문서가 없습니다." />
      <aside className="rec-side" aria-label="이력 정보">
        <h1>{record.title}</h1>
        <dl className="facts">
          <dt>종류</dt>
          <dd>{RECORD_LABEL[record.kind]}</dd>
          <dt>찾은 말</dt>
          <dd>{words || '—'}</dd>
          <dt>문서</dt>
          <dd>{record.files.join(' · ')}</dd>
          <dt>고객 · 시기</dt>
          <dd className="slot-note">검색 API가 아직 주지 않는 값입니다.</dd>
        </dl>
        <h2>찾은 조각</h2>
        <ul className="stack">
          {record.docs.map((doc) => (
            <li key={doc.key} className="rec-item">
              <button type="button" className="rec-doc" aria-pressed={(docKey || record.docs[0].key) === doc.key} onClick={() => setDocKey(doc.key)}>
                <strong>{doc.name}</strong>
                <small className="muted">{doc.detail}</small>
                <Snippet text={doc.leaves[0]?.units[0]?.text ?? ''} words={words} />
              </button>
            </li>
          ))}
        </ul>
      </aside>
    </div>
  )
}

const GROUPS: { id: HistoryGroup; label: string }[] = [
  { id: 'none', label: '모두' },
  { id: 'customer', label: '고객별' },
  { id: 'year', label: '시기별' },
]

export function HistoryPage() {
  const me = useMe()
  const [params, setParams] = useSearchParams()
  const words = params.get('q') ?? ''
  const open = params.get('open') ?? ''
  const [typed, setTyped] = useState(words)
  const [scopeIndex, setScopeIndex] = useState(0)
  const [department, setDepartment] = useState('')
  const [filter, setFilter] = useState({ kind: '' as '' | RecordKind, customer: '', year: '' })
  const [group, setGroup] = useState<HistoryGroup>('none')
  const [tabs, setTabs] = useState<OpenTab[]>(readTabs)
  const scope = me.scopes[scopeIndex]

  const lists = useLoad(async () => {
    const [intakes, workflows] = await Promise.all([listIntakes(), listWorkflows()])
    return closedRecords(intakes, workflows)
  }, 'history-closed')
  const search = useLoad<QaChunk[]>(
    async () =>
      words && scope
        ? searchEvidence({
            company: scope.company,
            division: scope.division,
            question: words,
            scope: 'history',
            ...(department ? { department } : {}),
            params: { history: { top_k: TOP } },
          })
        : [],
    `history-search:${words}|${department}|${scopeIndex}`,
  )
  const closed = lists.data ?? []
  const found = foundRecords(search.data ?? [])
  const records = [...matchRecords(closed, words), ...found]
  const opened = [...closed, ...found].find((r) => r.open === open)

  // The opened record joins the tabs as soon as its title is known.
  const kept = opened ? withTab(tabs, { open, title: opened.title, words: opened.kind === 'rfq' ? '' : words }) : tabs
  if (kept !== tabs) {
    setTabs(kept)
    saveTabs(kept)
  }

  function closeTab(tab: OpenTab) {
    const rest = tabs.filter((t) => t.open !== tab.open)
    setTabs(rest)
    saveTabs(rest)
    if (tab.open === open) setParams(words ? { q: words } : {})
  }

  function submit(event: FormEvent) {
    event.preventDefault()
    const text = typed.trim()
    setParams(text ? { q: text } : {})
  }

  if (!scope) return <div className="card empty">과거 이력을 볼 수 있는 회사 · 사업부 권한이 없습니다.</div>

  const strip = tabs.length > 0 && (
    <nav className="rec-tabs" aria-label="열어 둔 이력">
      <Link to={historyLink('', words)} className="rec-tab" aria-current={open ? undefined : 'page'} onClick={() => setTyped(words)}>
        <Icon name="db" />
        목록
      </Link>
      {tabs.map((tab) => (
        <span key={tab.open} className="rec-tab" aria-current={tab.open === open ? 'page' : undefined}>
          <Link to={historyLink(tab.open, tab.words)} onClick={() => setTyped(tab.words)}>
            {tab.title}
          </Link>
          <button type="button" aria-label={`${tab.title} 닫기`} onClick={() => closeTab(tab)}>
            <Icon name="close" />
          </button>
        </span>
      ))}
    </nav>
  )

  if (open)
    return (
      <section className="rec">
        {strip}
        {open.startsWith('rfq:') ? (
          <RfqRecord key={open} id={open.slice('rfq:'.length)} />
        ) : opened ? (
          <FoundRecord key={open} record={opened} words={words} />
        ) : search.loading ? (
          <p className="muted">이력을 찾는 중…</p>
        ) : (
          <>
            <ErrorBox error={search.error} onRetry={search.reload} />
            <div className="card empty">
              이 이력을 다시 찾지 못했습니다. <Link to={historyLink('', words)}>목록으로</Link>
            </div>
          </>
        )}
      </section>
    )

  const customers = [...new Set(records.map((r) => r.customer).filter(Boolean))].sort((a, b) => a.localeCompare(b, 'ko'))
  const years = [...new Set(records.map(yearOf).filter(Boolean))].sort().reverse()
  const shown = filterRecords(records, filter)
  const filtered = Boolean(filter.kind || filter.customer || filter.year)
  return (
    <section>
      <div className="page-head">
        <div>
          <p className="eyebrow">
            {scope.company} · {scope.division}
          </p>
          <h1>과거 이력</h1>
          <p className="muted">끝난 RFQ와 등록된 과거 사례 · 사내 문서를 찾아 열어 봅니다.</p>
        </div>
      </div>
      {strip}
      <form className="hist-search" onSubmit={submit} role="search">
        <label className="search-box">
          <Icon name="search" />
          <input
            type="search"
            value={typed}
            maxLength={2000}
            placeholder="문서 안의 글까지 찾습니다 — 예: 외주 도금 리드타임"
            aria-label="과거 이력 검색"
            onChange={(e) => setTyped(e.target.value)}
          />
        </label>
        <button type="submit" className="button" disabled={search.loading && Boolean(words)}>
          {search.loading && words ? '찾는 중…' : '찾기'}
        </button>
      </form>
      <div className="hist-filters">
        <label>
          종류
          <select value={filter.kind} onChange={(e) => setFilter({ ...filter, kind: e.target.value as '' | RecordKind })}>
            <option value="">전체</option>
            {(Object.keys(RECORD_LABEL) as RecordKind[]).map((kind) => (
              <option key={kind} value={kind}>
                {RECORD_LABEL[kind]}
              </option>
            ))}
          </select>
        </label>
        <label>
          고객
          <select value={filter.customer} onChange={(e) => setFilter({ ...filter, customer: e.target.value })}>
            <option value="">전체</option>
            {customers.map((c) => (
              <option key={c}>{c}</option>
            ))}
          </select>
        </label>
        <label>
          시기
          <select value={filter.year} onChange={(e) => setFilter({ ...filter, year: e.target.value })}>
            <option value="">전체</option>
            {years.map((y) => (
              <option key={y} value={y}>
                {y}년
              </option>
            ))}
          </select>
        </label>
        <label title="검색할 때 이 부서의 이력에서만 찾습니다.">
          부서 이력
          <select value={department} onChange={(e) => setDepartment(e.target.value)}>
            <option value="">전체</option>
            {scope.departments.map((d) => (
              <option key={d}>{d}</option>
            ))}
          </select>
        </label>
        {me.scopes.length > 1 && (
          <label>
            회사 · 사업부
            <select value={scopeIndex} onChange={(e) => setScopeIndex(Number(e.target.value))}>
              {me.scopes.map((s, i) => (
                <option key={`${s.company}/${s.division}`} value={i}>
                  {s.company} {s.division}
                </option>
              ))}
            </select>
          </label>
        )}
        {filtered && (
          <button type="button" className="button-small button-ghost" onClick={() => setFilter({ kind: '', customer: '', year: '' })}>
            필터 지우기
          </button>
        )}
        <div className="seg" role="group" aria-label="묶어 보기">
          {GROUPS.map((g) => (
            <button key={g.id} type="button" aria-pressed={group === g.id} onClick={() => setGroup(g.id)}>
              {g.label}
            </button>
          ))}
          <button type="button" disabled title="부품번호를 주는 API가 아직 없습니다.">
            부품별
          </button>
        </div>
      </div>
      <ErrorBox error={lists.error} onRetry={lists.reload} />
      <ErrorBox error={search.error} onRetry={search.reload} />
      <p className="hint hist-count">
        {shown.length}건{words && ` · 「${words}」로 찾음`}
      </p>
      {shown.length === 0 ? (
        <div className="card empty">
          {lists.loading || (search.loading && words)
            ? '찾는 중…'
            : records.length
              ? '필터에 맞는 이력이 없습니다.'
              : words
                ? '맞는 이력이 없습니다.'
                : '최종 승인한 RFQ가 아직 없습니다. 검색하면 등록된 과거 사례와 사내 문서를 찾습니다.'}
        </div>
      ) : (
        groupRecords(shown, group).map((g) => (
          <div key={g.label} className="table-wrap hist-table">
            {g.label && (
              <h2 className="hist-group">
                {g.label} <span className="muted">{g.items.length}건</span>
              </h2>
            )}
            <table>
              <thead>
                <tr>
                  <th>종류</th>
                  <th>이력</th>
                  <th>고객</th>
                  <th>시기</th>
                  <th>문서</th>
                </tr>
              </thead>
              <tbody>
                {g.items.map((r) => (
                  <tr key={r.open}>
                    <td>
                      <span className={`badge kind-${r.kind}`}>{RECORD_LABEL[r.kind]}</span>
                    </td>
                    <td className="wrap">
                      <Link className="row-link" to={historyLink(r.open, words)}>
                        {r.title}
                      </Link>
                      {r.snippet && <Snippet text={r.snippet} words={words} />}
                    </td>
                    <td>{r.customer || '—'}</td>
                    <td>{r.at ? formatDateTime(r.at) : '—'}</td>
                    <td className="wrap muted small">{r.files.join(' · ') || '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ))
      )}
      <p className="slot-note">
        등록된 과거 사례 · 사내 문서의 전체 목록을 주는 API가 아직 없습니다 — 검색으로 찾은 것만 표에 섭니다. 고객 · 시기 · 부품 칸도 그
        API가 생기면 채워집니다.
      </p>
    </section>
  )
}
