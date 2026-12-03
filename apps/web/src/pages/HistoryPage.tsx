import { useState, type FormEvent } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import {
  getHistoryCase,
  getHistoryDocument,
  getIntake,
  getIntakeChunks,
  getWorkflow,
  listHistory,
  listIntakes,
  listWorkflows,
  searchEvidence,
  type CompanyScope,
} from '../api/endpoints'
import type { QaChunk, WorkflowView } from '../api/types'
import { DocViewer } from '../components/DocViewer'
import { ErrorBox } from '../components/ErrorBox'
import { Icon } from '../components/Icon'
import { historyDoc, rfqDocs, type Mark } from '../lib/evidence'
import { formatDateTime } from '../lib/format'
import {
  caseRecords,
  closedRecords,
  customerName,
  documentRecords,
  filterChoices,
  filterRecords,
  groupRecords,
  historyLink,
  hitsOf,
  NO_FILTER,
  parseOpen,
  partName,
  RECORD_LABEL,
  searchRecords,
  snippetOf,
  withTab,
  type HistoryFilter,
  type HistoryGroup,
  type OpenTab,
  type RecordKind,
} from '../lib/history'
import { useLoad } from '../lib/useLoad'
import { useMe } from '../sessionContext'

// 과거 이력 — 과거 업무 이력을 DB 처럼 찾고 열어 본다(11/30 회의). 끝난 RFQ 는 접수 · 진행 목록에서, 등록된 과거 사례 · 사내
// 문서는 이력 열람 API(GET /api/v1/history/…)에서 받는다. 검색어는 이력의 칸(고객 · 품번 · 부서 · 문서 이름)과, 검색
// API(모델을 부르지 않는다)로 문서 안의 글까지 찾는다. 연 이력은 원문 전체를 보이고 찾은 글을 짚는다.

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

/** Lines of facts beside an opened record; empty values are left out. */
function Facts({ rows }: { rows: [string, string][] }) {
  return (
    <dl className="facts">
      {rows
        .filter(([, value]) => value)
        .flatMap(([label, value]) => [<dt key={`${label}-t`}>{label}</dt>, <dd key={`${label}-d`}>{value}</dd>])}
    </dl>
  )
}

const FOUND = { step: '찾은 곳', mark: '찾은 글' }

/** A past case: every document it holds with its whole text, and what the case was about. */
function CaseRecord({ scope, id, marks, words }: { scope: CompanyScope; id: string; marks: Mark[]; words: string }) {
  const [docKey, setDocKey] = useState('')
  const [active, setActive] = useState<number | null>(marks[0]?.n ?? null)
  const load = useLoad(() => getHistoryCase(scope, id), `history-case:${scope.company}/${scope.division}/${id}`)
  if (!load.data) return load.error ? <ErrorBox error={load.error} onRetry={load.reload} /> : <p className="muted">불러오는 중…</p>
  const { case: info, documents } = load.data
  const docs = documents.map((d) => historyDoc(d, true))
  const shown = marks.filter((m) => docs.some((d) => d.key === m.doc))
  const at = shown.find((m) => m.n === active)
  return (
    <div className="rec-layout">
      <DocViewer
        docs={docs}
        tag={RECORD_LABEL.case}
        noun={FOUND}
        marks={shown}
        active={at ? active : null}
        docKey={docKey || at?.doc || ''}
        onDoc={setDocKey}
        onMark={(n) => {
          setActive(n)
          setDocKey('')
        }}
        empty="문서가 없습니다."
      />
      <aside className="rec-side" aria-label="이력 정보">
        <h1>{[info.case_id, info.request].filter(Boolean).join(' · ')}</h1>
        <Facts
          rows={[
            ['종류', RECORD_LABEL.case],
            ['고객', customerName(info.customer)],
            ['부품', info.parts.map(partName).join(' · ')],
            ['도면', info.drawings.join(' · ')],
            ['프로그램', info.programs.join(' · ')],
            ['접수', info.received_on],
            ['기간', [info.period_from, info.period_to].filter(Boolean).join(' ~ ')],
            ['부서', info.departments.join(' · ')],
            ['주제', info.topics.join(' · ')],
          ]}
        />
        <div className="actions">
          <Link className="button button-small" to="/chatbot">
            <Icon name="chat" />
            챗봇에 묻기
          </Link>
        </div>
        {shown.length > 0 && (
          <p className="hint">
            「{words}」로 찾은 글 {shown.length}곳을 원문에 짚어 두었습니다.
          </p>
        )}
        <h2>문서 {documents.length}건</h2>
        <ul className="stack">
          {documents.map((d, i) => (
            <li key={docs[i].key} className="rec-item">
              <button
                type="button"
                className="rec-doc"
                aria-pressed={(docKey || at?.doc || docs[0].key) === docs[i].key}
                onClick={() => setDocKey(docs[i].key)}
              >
                <strong>{d.title || d.doc_id}</strong>
                <small className="muted">
                  {[d.kind_label, d.department, d.date, `${d.pieces}조각`].filter(Boolean).join(' · ')}
                </small>
              </button>
            </li>
          ))}
        </ul>
      </aside>
    </div>
  )
}

/** A company document (a standard, a ledger) with its whole text. */
function DocumentRecord({ scope, id, revision, marks, words }: { scope: CompanyScope; id: string; revision: string; marks: Mark[]; words: string }) {
  const [active, setActive] = useState<number | null>(marks[0]?.n ?? null)
  const load = useLoad(
    () => getHistoryDocument(scope, { doc_id: id, revision }),
    `history-doc:${scope.company}/${scope.division}/${id}/${revision}`,
  )
  if (!load.data) return load.error ? <ErrorBox error={load.error} onRetry={load.reload} /> : <p className="muted">불러오는 중…</p>
  const document = load.data
  const doc = historyDoc(document)
  const shown = marks.filter((m) => m.doc === doc.key)
  return (
    <div className="rec-layout">
      <DocViewer
        docs={[doc]}
        tag={RECORD_LABEL.document}
        noun={FOUND}
        marks={shown}
        active={shown.some((m) => m.n === active) ? active : null}
        docKey={doc.key}
        onDoc={() => {}}
        onMark={setActive}
        empty="문서가 없습니다."
      />
      <aside className="rec-side" aria-label="이력 정보">
        <h1>{document.title || document.doc_id}</h1>
        <Facts
          rows={[
            ['종류', RECORD_LABEL.document],
            ['문서번호', document.doc_id],
            ['개정', document.revision],
            ['작성 · 발행', document.date],
            ['적용 대상', document.target],
            ['시행', document.effective_from ? formatDateTime(document.effective_from) : ''],
            ['만료', document.effective_until ? formatDateTime(document.effective_until) : ''],
            ['파일', document.source_name],
            ['분량', `${document.pieces}조각`],
          ]}
        />
        <div className="actions">
          <Link className="button button-small" to="/chatbot">
            <Icon name="chat" />
            챗봇에 묻기
          </Link>
        </div>
        {shown.length > 0 && (
          <p className="hint">
            「{words}」로 찾은 글 {shown.length}곳을 원문에 짚어 두었습니다.
          </p>
        )}
      </aside>
    </div>
  )
}

const GROUPS: { id: HistoryGroup; label: string }[] = [
  { id: 'none', label: '모두' },
  { id: 'customer', label: '고객별' },
  { id: 'year', label: '시기별' },
  { id: 'part', label: '부품별' },
]

export function HistoryPage() {
  const me = useMe()
  const [params, setParams] = useSearchParams()
  const words = params.get('q') ?? ''
  const open = params.get('open') ?? ''
  const [typed, setTyped] = useState(words)
  const [scopeIndex, setScopeIndex] = useState(0)
  const [filter, setFilter] = useState<HistoryFilter>(NO_FILTER)
  const [group, setGroup] = useState<HistoryGroup>('none')
  const [tabs, setTabs] = useState<OpenTab[]>(readTabs)
  const scope = me.scopes[scopeIndex]
  const scopeKey = scope ? `${scope.company}/${scope.division}` : ''

  // Finished RFQs and the registered history are read apart: one failing leaves the other on the list.
  const finished = useLoad(async () => {
    const [intakes, workflows] = await Promise.all([listIntakes(), listWorkflows()])
    return closedRecords(intakes, workflows)
  }, 'history-closed')
  const registered = useLoad(
    async () => (scope ? listHistory(scope) : null),
    `history-records:${scopeKey}`,
  )
  // Words are also looked up inside the documents; the search costs no model call.
  const search = useLoad<QaChunk[]>(
    async () =>
      words && scope
        ? searchEvidence({ company: scope.company, division: scope.division, question: words, scope: 'history', params: { history: { top_k: TOP } } })
        : [],
    `history-search:${words}|${scopeKey}`,
  )
  const all = [
    ...(finished.data ?? []),
    ...caseRecords(registered.data?.cases ?? []),
    ...documentRecords(registered.data?.documents ?? []),
  ]
  const hits = hitsOf(search.data ?? [])
  const records = searchRecords(all, words, hits)
  const opened = all.find((r) => r.open === open)
  const target = parseOpen(open)

  // The opened record joins the tabs as soon as its title is known.
  const kept = opened ? withTab(tabs, { open, title: opened.title, words }) : tabs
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
        {target?.kind === 'rfq' ? (
          <RfqRecord key={open} id={target.id} />
        ) : target?.kind === 'case' ? (
          <CaseRecord key={`${open}|${words}|${search.loading}`} scope={scope} id={target.id} marks={hits.get(open)?.marks ?? []} words={words} />
        ) : target?.kind === 'document' ? (
          <DocumentRecord
            key={`${open}|${words}|${search.loading}`}
            scope={scope}
            id={target.id}
            revision={target.revision}
            marks={hits.get(open)?.marks ?? []}
            words={words}
          />
        ) : (
          <div className="card empty">
            이 이력을 찾지 못했습니다. <Link to={historyLink('', words)}>목록으로</Link>
          </div>
        )}
      </section>
    )

  const choices = filterChoices(all)
  const shown = filterRecords(records, filter)
  const filtered = Object.values(filter).some(Boolean)
  const loading = finished.loading || registered.loading || (search.loading && Boolean(words))
  const pick = (key: keyof HistoryFilter) => (e: { target: { value: string } }) => setFilter({ ...filter, [key]: e.target.value })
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
            placeholder="고객 · 품번 · 문서 이름, 문서 안의 글까지 찾습니다 — 예: 외주 도금 리드타임"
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
          <select value={filter.customer} onChange={pick('customer')}>
            <option value="">전체</option>
            {choices.customers.map((c) => (
              <option key={c}>{c}</option>
            ))}
          </select>
        </label>
        <label>
          부품
          <select value={filter.part} onChange={pick('part')}>
            <option value="">전체</option>
            {choices.parts.map((p) => (
              <option key={p}>{p}</option>
            ))}
          </select>
        </label>
        <label>
          시기
          <select value={filter.year} onChange={pick('year')}>
            <option value="">전체</option>
            {choices.years.map((y) => (
              <option key={y} value={y}>
                {y}년
              </option>
            ))}
          </select>
        </label>
        <label>
          부서
          <select value={filter.department} onChange={pick('department')}>
            <option value="">전체</option>
            {choices.departments.map((d) => (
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
          <button type="button" className="button-small button-ghost" onClick={() => setFilter(NO_FILTER)}>
            필터 지우기
          </button>
        )}
        <div className="seg" role="group" aria-label="묶어 보기">
          {GROUPS.map((g) => (
            <button key={g.id} type="button" aria-pressed={group === g.id} onClick={() => setGroup(g.id)}>
              {g.label}
            </button>
          ))}
        </div>
      </div>
      <ErrorBox error={finished.error} onRetry={finished.reload} />
      <ErrorBox error={registered.error} onRetry={registered.reload} />
      <ErrorBox error={search.error} onRetry={search.reload} />
      <p className="hint hist-count">
        {shown.length}건{words && ` · 「${words}」로 찾음`}
        {filtered && ` · 전체 ${records.length}건 가운데`}
      </p>
      {shown.length === 0 ? (
        <div className="card empty">
          {loading
            ? '찾는 중…'
            : records.length
              ? '필터에 맞는 이력이 없습니다.'
              : words
                ? '맞는 이력이 없습니다.'
                : '등록된 과거 이력이 없습니다. 이력을 등록하거나(register-history) RFQ를 최종 승인하면 여기에 쌓입니다.'}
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
                  <th>부품</th>
                  <th>시기</th>
                  <th>부서</th>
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
                      {r.detail && <span className="muted small"> · {r.detail}</span>}
                      {r.snippet && <Snippet text={r.snippet} words={words} />}
                    </td>
                    <td>{r.customer || '—'}</td>
                    <td className="wrap">{r.parts.join(' · ') || '—'}</td>
                    <td>{r.at ? (r.at.length > 10 ? formatDateTime(r.at) : r.at) : '—'}</td>
                    <td className="wrap muted small">{r.departments.join(' · ') || '—'}</td>
                    <td className="wrap muted small">{r.kind === 'rfq' ? r.files.join(' · ') || '—' : `${r.files.length}건`}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ))
      )}
    </section>
  )
}
