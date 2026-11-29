// Display rules and request builders for the A pipeline screens (docs/A_PIPELINE.md).
import type {
  Draft,
  DraftSource,
  ModelTrace,
  PointKind,
  Question,
  Report,
  RetrievedCase,
  ReviewPoint,
  SourceOrigin,
  SourceWarning,
  Submission,
  WorkflowView,
} from '../api/types'

export const KIND_LABELS: Record<string, string> = {
  requirement: '요구',
  drawing_identity: '도면 품번',
  drawing_review: '도면 검토',
  source_condition: '적용 조건',
}

export const POINT_LABELS: Record<PointKind, string> = {
  customer: '고객 요구',
  prerequisite: '내부 전제',
  advisory: '참고',
}

export const ITEM_LABELS: Record<string, [string, string]> = {
  verified: ['확인됨', 'done'],
  pending: ['회신 대기', 'neutral'],
  needs_review: ['재검토', 'warn'],
  conflict: ['부서 간 상충', 'danger'],
  source_conflict: ['고객 원문 상충', 'review'],
  unassigned: ['미배정', 'neutral'],
}

export const REVIEWER_LABELS: Record<string, string> = {
  answered: '답변',
  partial: '일부',
  unanswered: '미답',
  uncertain: '불명확',
  pending: '대기',
}

export const DECISION_LABELS: Record<string, string> = {
  send_interim: '중간 회신 보내기',
  wait_for_replies: '회신 더 기다리기',
  approve_final: '최종 승인',
}

export const BASIS_LABELS: Record<string, string> = {
  customer_requirement: '고객 요구',
  company_document: '사내 근거',
  precedent: '과거 사례',
}

/** What each step does while the page waits (model calls take seconds to minutes). */
export const ACTION_PROGRESS: Record<string, string> = {
  a2: '원문에서 고객 요구를 추출하는 중',
  'a2/review': '원문 검토 판정을 기록하는 중',
  'a3/propose': '과거 사례를 찾아 부서 배정을 제안하는 중',
  'a3/confirm': '배정을 확정하는 중',
  'a4/draft': '근거를 찾아 회신 초안을 만드는 중',
  'a4/submit': '회신을 제출하는 중',
  a5: '부서 회신을 고객 요구별로 대조하는 중',
  'a5/requery': '재질의를 등록하는 중',
  'a5/decision': '결정을 기록하는 중',
  'a5/edit': '회신 수정본을 저장하는 중',
}

/** The reply as it stands: the frozen text after approval, else the owner's rewrite, else the generated draft. */
export function replyText(report: Report): { text: string; kind: 'final' | 'edited' | 'generated' } {
  if (report.final_reply) return { text: report.final_reply.text, kind: 'final' }
  if (report.owner_edit) return { text: report.owner_edit.text, kind: 'edited' }
  return { text: report.customer_draft, kind: 'generated' }
}

/** Warnings that kept an A5 result interim, split into A2 candidates awaiting review and other source warnings. */
export function warningCounts(warnings: SourceWarning[] = []): { total: number; pendingReview: number } {
  const pendingReview = warnings.filter((w) => (w.reason ?? w.code) === 'a2_pending_review').length
  return { total: warnings.length, pendingReview }
}

export const excerpt = (text = '', size = 160) => (text.length > size ? `${text.slice(0, size)}…` : text)

export function originLabel(origin: SourceOrigin): string {
  switch (origin.kind) {
    case 'lines':
      return origin.lines ?? '원문 줄'
    case 'page':
      return `${origin.page}쪽`
    case 'cells':
      return origin.cells ? `${origin.sheet}!${origin.cells}` : `시트 ${origin.sheet}`
    case 'paragraph':
      return `${origin.paragraph}번째 문단`
    case 'table':
      return `표 ${origin.table} · ${origin.row}행`
    case 'svg_node':
      return `도면 글 ${origin.ordinal}`
    default:
      return origin.kind
  }
}

export function sourceLabel(source: DraftSource): string {
  if (source.kind === 'current_rfq') {
    const where = (source.origins ?? []).map(originLabel).join(', ')
    return [source.filename ?? '현재 RFQ', where].filter(Boolean).join(' · ')
  }
  const revision = source.revision ? `개정 ${source.revision}` : ''
  return [source.case_id, source.title ?? source.doc_id, revision, source.locator].filter(Boolean).join(' · ')
}

/** The past cases the model actually used for its proposal, in its order. */
export function casesUsed(question: Question): RetrievedCase[] {
  const byId = new Map((question.retrieved_cases ?? []).map((c) => [c.evidence_id, c]))
  return (question.evidence_ids ?? []).flatMap((id) => (byId.has(id) ? [byId.get(id)!] : []))
}

export const assigned = (question: Pick<Question, 'primary_department' | 'support_departments'>) =>
  [question.primary_department, ...question.support_departments].filter((d): d is string => !!d)

// ── A3 confirmation

export interface PointEdit {
  kind: PointKind
  text: string
  reason: string
  responsible: string[]
}

export interface QuestionEdit {
  question: string
  primary: string
  support: string[]
  points: Record<string, PointEdit>
}

export function initialEdit(question: Question): QuestionEdit {
  const departments = assigned(question)
  return {
    question: question.question,
    primary: question.primary_department ?? '',
    support: [...question.support_departments],
    points: Object.fromEntries(
      question.review_points.map((p) => [
        p.point_id,
        { kind: p.kind, text: p.text, reason: p.reason, responsible: p.responsible_departments ?? departments },
      ]),
    ),
  }
}

/** Problems the server would refuse with 422, so the form can say them first. */
export function editProblems(question: Question, edit: QuestionEdit): string[] {
  const problems: string[] = []
  const id = question.question_id
  if (!edit.question.trim()) problems.push(`${id}: 검토 질문이 비어 있습니다.`)
  if (!edit.primary) problems.push(`${id}: 주관 부서를 고르세요.`)
  const team = [edit.primary, ...edit.support].filter(Boolean)
  for (const point of question.review_points) {
    const change = edit.points[point.point_id]
    const changed = change.kind !== point.kind || change.text.trim() !== point.text
    if (changed && change.reason.trim() === point.reason) problems.push(`${point.point_id}: 바꾼 이유를 적으세요.`)
    if (!change.responsible.some((d) => team.includes(d)))
      problems.push(`${point.point_id}: 담당 부서를 하나 이상 고르세요.`)
  }
  return problems
}

export function decisionFor(question: Question, edit: QuestionEdit) {
  const team = [edit.primary, ...edit.support.filter((d) => d !== edit.primary)]
  return {
    question_id: question.question_id,
    ...(edit.question.trim() !== question.question ? { question: edit.question.trim() } : {}),
    primary_department: edit.primary,
    support_departments: team.slice(1),
    review_points: question.review_points.map((point) => {
      const change = edit.points[point.point_id]
      const changed = change.kind !== point.kind || change.text.trim() !== point.text
      return {
        point_id: point.point_id,
        ...(changed ? { kind: change.kind, text: change.text.trim(), reason: change.reason.trim() } : {}),
        responsible_departments: change.responsible.filter((d) => team.includes(d)),
      }
    }),
  }
}

// ── A4 department work

export interface ReplyTask {
  question: Question
  department: string
  points: ReviewPoint[]
  pending: ReviewPoint[]
  draft?: Draft // the open draft waiting to be submitted
  submissions: Submission[]
  requeries: WorkflowView['requeries']
  /** point_id to send with a new draft; undefined drafts every pending point at once */
  draftPoint?: string
}

const pair = (row: { question_id: string; department: string }, question: Question, department: string) =>
  row.question_id === question.question_id && row.department === department

/** One task per confirmed question and assigned department, mirroring the server's draft/submit rules. */
export function replyTasks(view: WorkflowView, departments: string[]): ReplyTask[] {
  const tasks: ReplyTask[] = []
  for (const question of view.questions) {
    if (question.status !== 'confirmed') continue
    const team = assigned(question)
    for (const department of team.filter((d) => departments.includes(d))) {
      const points = question.review_points.filter((p) => (p.responsible_departments ?? team).includes(department))
      if (!points.length) continue
      const ids = points.map((p) => p.point_id)
      const submissions = view.submissions.filter((s) => pair(s, question, department))
      const covered = new Set(submissions.flatMap((s) => s.target_point_ids ?? ids))
      const pending = points.filter((p) => !covered.has(p.point_id))
      const requeries = view.requeries.filter((r) => pair(r, question, department))
      const open = requeries.filter((r) => r.status === 'open' && r.point_id)
      const draft = view.drafts.find(
        (d) => pair(d, question, department) && (d.target_point_ids ?? ids).some((id) => !covered.has(id)),
      )
      const draftPoint =
        open[0]?.point_id ?? (pending.length && pending.length < points.length ? pending[0].point_id : undefined)
      tasks.push({ question, department, points, pending, draft, submissions, requeries, draftPoint })
    }
  }
  return tasks
}

// ── Audit

export function traceSummary(trace: ModelTrace[] = []) {
  const ok = trace.filter((t) => t.status === 'ok')
  return {
    calls: trace.length,
    failed: trace.length - ok.length,
    tokens: trace.reduce((sum, t) => sum + (t.usage?.total_tokens ?? 0), 0),
    seconds: Math.round(trace.reduce((sum, t) => sum + (t.duration_ms ?? 0), 0) / 100) / 10,
  }
}

// ── Review page navigation: one section at a time

export type ReviewTab = 'requirements' | 'assignment' | 'replies' | 'report' | 'history'

export const OWNER_TABS: ReviewTab[] = ['requirements', 'assignment', 'replies', 'report', 'history']
export const DEPARTMENT_TABS: ReviewTab[] = ['replies', 'requirements']

export const TAB_LABELS: Record<ReviewTab, string> = {
  requirements: '고객 요구',
  assignment: '부서 배정',
  replies: '부서 회신',
  report: '취합 · 결정',
  history: '진행 기록',
}

/** The section holding the next action for this stage. */
export function defaultTab(stage: WorkflowView['stage'], owner: boolean): ReviewTab {
  if (!owner) return 'replies'
  if (stage === 'A1') return 'requirements'
  if (stage === 'A2' || stage === 'A3.proposed') return 'assignment'
  if (stage === 'A3.confirmed' || stage === 'A4') return 'replies'
  return 'report'
}

/** Short state shown next to each sidebar entry. */
export function tabStatus(tab: ReviewTab, view: WorkflowView, departments: string[]): string {
  switch (tab) {
    case 'requirements':
      return view.requirements.length ? `${view.requirements.length}건` : '실행 전'
    case 'assignment':
      if (!view.questions.length) return '제안 전'
      return view.questions.every((q) => q.status === 'confirmed') ? `확정 ${view.questions.length}` : '확정 필요'
    case 'replies': {
      const tasks = replyTasks(view, departments)
      return tasks.length ? `${tasks.filter((t) => !t.pending.length).length}/${tasks.length}` : '—'
    }
    case 'report':
      if (!view.report) return '실행 전'
      if (view.report.owner_decision) return DECISION_LABELS[view.report.owner_decision.decision] ?? '결정됨'
      return view.report.status === 'ready_for_review' ? '최종 검토 가능' : '중간 회신'
    case 'history':
      return `${view.events?.length ?? 0}`
  }
}
