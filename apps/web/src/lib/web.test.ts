import { describe, expect, it } from 'vitest'
import { ApiError, authHeaders, filenameFrom, toApiError } from '../api/client'
import type { Intake, WorkflowSummary } from '../api/types'
import { intakeRows, roleSummary, workflowLabel } from './format'
import { uploadProblems } from './upload'

describe('API client', () => {
  it('sends only the credentials that are set', () => {
    const both = authHeaders({ apiToken: 'web', actorKey: 'owner-key' })
    expect(both.get('Authorization')).toBe('Bearer web')
    expect(both.get('X-A-Actor-Key')).toBe('owner-key')
    const actorOnly = authHeaders({ apiToken: '', actorKey: 'k' }, { 'Content-Type': 'application/json' })
    expect(actorOnly.has('Authorization')).toBe(false)
    expect(actorOnly.get('Content-Type')).toBe('application/json')
  })

  it('reads the backend error envelope', async () => {
    const body = { error: { code: 'workflow_conflict', stage: 'a3/confirm', message: '배정 제안 단계가 필요합니다.' } }
    const error = await toApiError(new Response(JSON.stringify(body), { status: 409 }))
    expect(error).toBeInstanceOf(ApiError)
    expect([error.status, error.code, error.stage, error.message]).toEqual([409, 'workflow_conflict', 'a3/confirm', '배정 제안 단계가 필요합니다.'])
  })

  it('says the backend is unreachable when a proxy answers instead of the backend', async () => {
    const error = await toApiError(new Response('<html>Bad Gateway</html>', { status: 502 }))
    expect([error.code, error.message]).toEqual([
      'backend_unreachable',
      '백엔드 서버에 연결하지 못했습니다(HTTP 502). 백엔드가 실행 중인지 확인하세요.',
    ])
    const model = { error: { code: 'model_error', stage: 'a2', message: 'A2 응답 검증 실패' } }
    expect((await toApiError(new Response(JSON.stringify(model), { status: 502 }))).code).toBe('model_error')
    expect((await toApiError(new Response('', { status: 500 }))).message).toBe('요청이 실패했습니다 (HTTP 500).')
  })

  it('reads the download name the server gives', () => {
    expect(filenameFrom('attachment; filename="rfq-394b5e85-final.xlsx"')).toBe('rfq-394b5e85-final.xlsx')
    expect(filenameFrom("attachment; filename*=UTF-8''%ED%9A%8C%EC%8B%A0.docx")).toBe('회신.docx')
    expect(filenameFrom('attachment; filename=draft.docx')).toBe('draft.docx')
    expect(filenameFrom('attachment')).toBeNull()
    expect(filenameFrom(null)).toBeNull()
  })
})

const intake = (id: string, received_at: string) => ({ id, received_at, documents: [] }) as unknown as Intake
const workflow = (intake_id: string, extra: Partial<WorkflowSummary> = {}) =>
  ({ intake_id, stage: 'A4', closed: false, pending_replies: [], ...extra }) as WorkflowSummary

describe('RFQ list', () => {
  it('orders RFQs newest first and attaches started workflows', () => {
    const rows = intakeRows(
      [intake('a', '2025-10-01T09:00:00+09:00'), intake('b', '2025-10-02T09:00:00+09:00')],
      [workflow('a')],
    )
    expect(rows.map((r) => [r.intake.id, r.workflow?.intake_id])).toEqual([['b', undefined], ['a', 'a']])
  })

  it('labels workflow states', () => {
    expect(workflowLabel(undefined)).toBe('검토 전')
    expect(workflowLabel(workflow('a'))).toBe('부서 회신 중')
    expect(workflowLabel(workflow('a', { stage: 'A5', closed: true }))).toBe('최종 승인')
  })

  it('summarizes the actor role', () => {
    expect(roleSummary({ actor: 'x', scopes: [] })).toBe('배정된 범위 없음')
    expect(
      roleSummary({
        actor: 'lab',
        scopes: [{ company: 'A', division: '금속부품', is_owner: false, departments: ['시험실'], my_departments: ['시험실'] }],
      }),
    ).toBe('A 금속부품 · 시험실')
  })
})

describe('upload checks', () => {
  const file = (name: string, size = 10) => ({ name, size })

  it('accepts the supported formats', () => {
    expect(uploadProblems(file('rfq.md'), [file('도면.svg'), file('mail.EML'), file('표.xlsx'), file('a.pdf'), file('요청서.DOCX'), file('사양.hwp'), file('견적.HWPX')])).toEqual([])
  })

  it('reports missing, unsupported, empty and oversized files', () => {
    expect(uploadProblems(null, [])).toEqual(['고객 요청 원문 파일을 선택하세요.'])
    const problems = uploadProblems(file('rfq.hwt'), [file('logo.png', 0), file('big.pdf', 11 * 1024 * 1024)])
    expect(problems).toHaveLength(4)
    expect(problems[0]).toContain('rfq.hwt')
    expect(problems.some((p) => p.includes('빈 파일'))).toBe(true)
    expect(problems.some((p) => p.includes('10MB'))).toBe(true)
  })

  it('checks the count and total size of one intake', () => {
    const many = Array.from({ length: 20 }, (_, i) => file(`a${i}.md`))
    expect(uploadProblems(file('rfq.md'), many)).toEqual(['한 번에 20개까지 올릴 수 있습니다.'])
    const heavy = Array.from({ length: 6 }, (_, i) => file(`a${i}.pdf`, 9 * 1024 * 1024))
    expect(uploadProblems(file('rfq.md'), heavy)).toEqual(['전체 크기가 50MB를 넘습니다.'])
  })
})
