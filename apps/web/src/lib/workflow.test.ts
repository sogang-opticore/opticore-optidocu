import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import type { Draft, Question, Report, Submission, WorkflowView } from '../api/types'
import { Replies } from '../pages/review/Replies'
import {
  casesUsed,
  decisionFor,
  defaultTab,
  editProblems,
  initialEdit,
  originLabel,
  replyTasks,
  replyText,
  sourceLabel,
  tabStatus,
  traceSummary,
  warningCounts,
} from './workflow'

const proposed: Question = {
  question_id: 'Q001',
  requirement_id: 'R001',
  question: '도금 변경 가능 여부와 납기',
  status: 'proposed',
  primary_department: null,
  support_departments: [],
  review_points: [
    { point_id: 'Q001-P01', requirement_id: 'R001', kind: 'customer', text: '아연도금 변경 가능 여부', reason: '고객 요청' },
    { point_id: 'Q001-P02', requirement_id: 'R001', kind: 'prerequisite', text: '협력사 도금 능력', reason: '외주 여부에 따라 답이 달라짐' },
  ],
  rationale: '근거 부족',
  evidence_ids: ['e2', 'e9'],
  retrieved_cases: [
    { evidence_id: 'e1', case_id: 'H03', text: '…' },
    { evidence_id: 'e2', case_id: 'H12', text: '…' },
  ],
}

describe('display labels', () => {
  it('names every kind of original location', () => {
    expect(
      [
        { kind: 'lines', lines: 'L5' },
        { kind: 'page', page: 2 },
        { kind: 'cells', sheet: '견적', cells: 'A2:C2' },
        { kind: 'paragraph', paragraph: 12 },
        { kind: 'table', table: 2, row: 3 },
        { kind: 'svg_node', ordinal: 4 },
      ].map((o) => originLabel(o as never)),
    ).toEqual(['L5', '2쪽', '견적!A2:C2', '12번째 문단', '표 2 · 3행', '도면 글 4'])
  })

  it('labels current RFQ text by file and place, and past records by case and locator', () => {
    expect(sourceLabel({ source_id: 'c1', kind: 'current_rfq', filename: 'rfq.md', origins: [{ kind: 'lines', lines: 'L15' }] })).toBe(
      'rfq.md · L15',
    )
    expect(sourceLabel({ source_id: 'h', kind: 'historical_reply', case_id: 'H21', doc_id: 'QTE-1', revision: 'B', locator: 'L14' })).toBe(
      'H21 · QTE-1 · 개정 B · L14',
    )
  })

  it('shows only the past cases the model used, in its order, ignoring unknown ids', () => {
    expect(casesUsed(proposed).map((c) => c.case_id)).toEqual(['H12'])
  })
})

describe('A3 confirmation', () => {
  it('asks for a primary department and a reason for a changed internal point', () => {
    const edit = initialEdit(proposed)
    expect(editProblems(proposed, edit)).toEqual(['Q001: 주관 부서를 고르세요.', 'Q001-P01: 담당 부서를 하나 이상 고르세요.', 'Q001-P02: 담당 부서를 하나 이상 고르세요.'])
    const chosen = { ...edit, primary: '품질', points: { ...edit.points } }
    chosen.points['Q001-P01'] = { ...chosen.points['Q001-P01'], responsible: ['품질'] }
    chosen.points['Q001-P02'] = { ...chosen.points['Q001-P02'], kind: 'advisory', responsible: ['품질'] }
    expect(editProblems(proposed, chosen)).toEqual(['Q001-P02: 바꾼 이유를 적으세요.'])
  })

  it('sends only accepted fields: unchanged points carry just their departments', () => {
    const edit = initialEdit(proposed)
    edit.primary = '품질'
    edit.support = ['구매', '품질']
    edit.points['Q001-P01'].responsible = ['품질', '생산'] // 생산 is not on the team any more
    edit.points['Q001-P02'] = { kind: 'advisory', text: '협력사 도금 능력', reason: '고객 답과 무관한 준비', responsible: ['구매'] }
    expect(decisionFor(proposed, edit)).toEqual({
      question_id: 'Q001',
      primary_department: '품질',
      support_departments: ['구매'],
      review_points: [
        { point_id: 'Q001-P01', responsible_departments: ['품질'] },
        { point_id: 'Q001-P02', kind: 'advisory', text: '협력사 도금 능력', reason: '고객 답과 무관한 준비', responsible_departments: ['구매'] },
      ],
    })
  })
})

const confirmed: Question = {
  ...proposed,
  status: 'confirmed',
  primary_department: '품질',
  support_departments: ['구매'],
  review_points: [
    { ...proposed.review_points[0], responsible_departments: ['품질', '구매'] },
    { ...proposed.review_points[1], responsible_departments: ['구매'] },
  ],
}
const draft = (department: string, extra: Partial<Draft> = {}): Draft => ({
  question_id: 'Q001',
  requirement_id: 'R001',
  question: '…',
  department,
  status: 'draft',
  draft_text: '',
  statements: [],
  open_questions: [],
  sources: [],
  ...extra,
})
const submission = (department: string, points: string[]): Submission => ({
  question_id: 'Q001',
  requirement_id: 'R001',
  department,
  submitted_by: 'x',
  submitted_at: '2025-10-02T09:00:00+09:00',
  status: 'submitted',
  answer_status: 'answered',
  answer: '…',
  evidence_ids: [],
  selected_sources: [],
  target_point_ids: points,
})
const view = (extra: Partial<WorkflowView>): WorkflowView =>
  ({ questions: [confirmed], drafts: [], submissions: [], requeries: [], ...extra }) as WorkflowView

describe('A4 department tasks', () => {
  it('shows reply actions per department even when the member is also an owner', () => {
    const current = view({ drafts: [draft('품질', { draft_text: '검토 완료' })] })
    const runner = { busy: null, run: async () => true }
    const render = (owner: boolean, myDepartments: string[]) =>
      renderToStaticMarkup(createElement(Replies, { view: current, runner, owner, myDepartments }))

    const qualityOwner = render(true, ['품질'])
    expect(qualityOwner).toContain('회신 제출')
    expect(qualityOwner).not.toContain('초안 만들기')
    const buyingOwner = render(true, ['구매'])
    expect(buyingOwner).toContain('초안 만들기')
    expect(buyingOwner).not.toContain('회신 제출')
    const ownerOnly = render(true, [])
    expect(ownerOnly).not.toContain('<button')
    expect(ownerOnly).toContain('구매')
    const qualityMember = render(false, ['품질'])
    expect(qualityMember).toContain('회신 제출')
    expect(qualityMember).not.toContain('구매')
  })

  it('gives each department only the points it answers', () => {
    const tasks = replyTasks(view({}), ['품질', '구매'])
    expect(tasks.map((t) => [t.department, t.points.map((p) => p.point_id), t.draftPoint])).toEqual([
      ['품질', ['Q001-P01'], undefined],
      ['구매', ['Q001-P01', 'Q001-P02'], undefined],
    ])
    expect(replyTasks(view({}), ['생산'])).toEqual([])
  })

  it('hides a submitted draft and drafts the reopened point after a requery', () => {
    const answered = view({
      drafts: [draft('구매', { target_point_ids: ['Q001-P01', 'Q001-P02'] })],
      submissions: [submission('구매', ['Q001-P01', 'Q001-P02'])],
    })
    const [, buying] = replyTasks(answered, ['품질', '구매'])
    expect([buying.pending.length, buying.draft]).toEqual([0, undefined])

    // The owner reopened P02: the server keeps P01's reply and drops the draft for P02.
    const reopened = view({
      submissions: [submission('구매', ['Q001-P01'])],
      requeries: [{ question_id: 'Q001', department: '구매', point_id: 'Q001-P02', message: '외주처 확인', requested_by: 'o', at: '', status: 'open' }],
    })
    const [, again] = replyTasks(reopened, ['구매', '품질'])
    expect([again.pending.map((p) => p.point_id), again.draftPoint, again.draft]).toEqual([['Q001-P02'], 'Q001-P02', undefined])
  })

  it('leaves unconfirmed questions out', () => {
    expect(replyTasks(view({ questions: [proposed] }), ['품질'])).toEqual([])
  })
})

describe('audit', () => {
  it('sums model calls, tokens and time', () => {
    expect(
      traceSummary([
        { stage: 'A2.extract', status: 'ok', duration_ms: 1387, usage: { total_tokens: 1500 } },
        { stage: 'A3.route', status: 'error', duration_ms: 4332 },
      ]),
    ).toEqual({ calls: 2, failed: 1, tokens: 1500, seconds: 5.7 })
  })
})

describe('review sections', () => {
  it('opens the section that holds the next action', () => {
    const stages = ['A1', 'A2', 'A3.proposed', 'A3.confirmed', 'A4', 'A5', 'A5.requery'] as const
    expect(stages.map((stage) => defaultTab(stage, true))).toEqual([
      'requirements',
      'assignment',
      'assignment',
      'replies',
      'replies',
      'report',
      'report',
    ])
    expect(defaultTab('A5', false)).toBe('replies')
  })

  it('summarizes each section for the sidebar', () => {
    const started = view({ questions: [], requirements: [], events: [] } as Partial<WorkflowView>)
    expect(['requirements', 'assignment', 'replies', 'report', 'history'].map((t) => tabStatus(t as never, started, []))).toEqual([
      '실행 전',
      '제안 전',
      '—',
      '실행 전',
      '0',
    ])
    const replying = view({
      requirements: [{ requirement_id: 'R001' }] as WorkflowView['requirements'],
      submissions: [submission('품질', ['Q001-P01'])],
      report: { status: 'interim', customer_draft: '', owner_options: [], owner_decision: null },
    })
    expect(tabStatus('requirements', replying, [])).toBe('1건')
    expect(tabStatus('assignment', replying, [])).toBe('확정 1')
    expect(tabStatus('replies', replying, ['품질', '구매'])).toBe('1/2')
    expect(tabStatus('report', replying, [])).toBe('중간 회신')
  })
})

describe('A5 reply', () => {
  const generated: Report = { status: 'ready_for_review', customer_draft: '생성 초안', owner_options: ['approve_final'], owner_decision: null }
  const edited: Report = { ...generated, owner_edit: { text: '고친 회신', edited_by: 'sales', warnings: [], at: '2026-11-27T01:00:00Z' } }

  it('shows the frozen text after approval, else the owner rewrite, else the generated draft', () => {
    expect(replyText(generated)).toEqual({ text: '생성 초안', kind: 'generated' })
    expect(replyText(edited)).toEqual({ text: '고친 회신', kind: 'edited' })
    const final = { text: '고친 회신', sha256: 'ab'.repeat(32), approved_by: 'sales', at: '2026-11-27T02:00:00Z', edited: true }
    expect(replyText({ ...edited, final_reply: final })).toEqual({ text: '고친 회신', kind: 'final' })
  })

  it('counts A2 candidates awaiting review among the warnings that keep a result interim', () => {
    expect(warningCounts(undefined)).toEqual({ total: 0, pendingReview: 0 })
    expect(warningCounts([{ reason: 'a2_pending_review' }, { code: 'image_not_read' }, { code: 'a2_pending_review' }])).toEqual({
      total: 3,
      pendingReview: 2,
    })
  })
})
