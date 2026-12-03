import { describe, expect, it } from 'vitest'
import type { Intake, PendingReply, WorkflowSummary } from '../api/types'
import type { IntakeRow } from './format'
import { dday, daysLeft, dueRows, filterRows, localInput, nextStep, openRows } from './home'

const pending = (requery_open = false) => ({ requery_open }) as PendingReply
const row = (id: string, flow: Partial<WorkflowSummary> | null, intake: Partial<Intake> = {}): IntakeRow => ({
  intake: { id, received_at: '2026-11-20T09:00:00+09:00', documents: [], customer: null, customer_request_id: null, ...intake } as unknown as Intake,
  workflow: flow ? ({ intake_id: id, closed: false, pending_replies: [], report_status: null, ...flow } as WorkflowSummary) : undefined,
})

describe('main page', () => {
  it('names the next step for the owner', () => {
    const step = (flow: Partial<WorkflowSummary> | null) => nextStep(row('a', flow), true)
    expect(step(null)).toEqual({ text: '검토 시작', mine: true })
    expect(step({ stage: 'A3.proposed' })).toEqual({ text: '배정 확인 · 확정', mine: true })
    expect(step({ stage: 'A4', pending_replies: [pending(), pending()] })).toEqual({ text: '부서 회신 2건 대기', mine: false })
    expect(step({ stage: 'A4' })).toEqual({ text: '회신 취합', mine: true })
    expect(step({ stage: 'A5.requery', pending_replies: [pending(true), pending()] })).toEqual({ text: '재질의 1건 대기', mine: false })
    expect(step({ stage: 'A5', report_status: 'ready_for_review' })).toEqual({ text: '최종 승인', mine: true })
    expect(step({ stage: 'A5', closed: true })).toEqual({ text: '최종 승인', mine: false })
  })

  it('names the next step for a department member', () => {
    const step = (list: PendingReply[]) => nextStep(row('a', { stage: 'A4', pending_replies: list }), false)
    expect(step([pending(), pending()])).toEqual({ text: '회신 2건 작성', mine: true })
    expect(step([pending(true), pending()])).toEqual({ text: '재질의 회신 1건', mine: true })
    expect(step([])).toEqual({ text: '회신 완료', mine: false })
  })

  it('lists open RFQs, the ones to act on first', () => {
    const rows = [
      row('wait', { stage: 'A4', pending_replies: [pending()] }, { received_at: '2026-11-28T09:00:00+09:00' }),
      row('done', { stage: 'A5', closed: true }),
      row('act', { stage: 'A3.proposed' }, { received_at: '2026-11-20T09:00:00+09:00' }),
      row('new', null, { received_at: '2026-11-27T09:00:00+09:00' }),
    ]
    expect(openRows(rows, true).map((r) => r.intake.id)).toEqual(['new', 'act', 'wait'])
  })

  it('counts days to the deadline by date and leaves out RFQs without one', () => {
    const now = new Date(2026, 10, 30, 22, 0)
    expect([daysLeft(new Date(2026, 11, 2, 9).toISOString(), now), daysLeft(new Date(2026, 10, 30, 1).toISOString(), now)]).toEqual([2, 0])
    expect([dday(3), dday(0), dday(-1)]).toEqual(['D-3', 'D-DAY', 'D+1'])
    const due = (d: number) => ({ reply_due_at: new Date(2026, 11, d, 12).toISOString() })
    const rows = [row('late', null, due(9)), row('none', null), row('soon', null, due(2)), row('closed', { closed: true }, due(1))]
    expect(dueRows(rows, now).map((d) => [d.row.intake.id, d.days])).toEqual([['soon', 2], ['late', 9]])
  })

  it('turns a stored deadline into the value of a datetime-local input', () => {
    const value = localInput('2026-12-10T08:00:00+00:00')
    // The input shows the browser's local time; read back, it is the same instant.
    expect(value).toMatch(/^2026-12-1[01]T\d{2}:00$/)
    expect(new Date(value).toISOString()).toBe('2026-12-10T08:00:00.000Z')
    expect([localInput(null), localInput(''), localInput('not a time')]).toEqual(['', '', ''])
  })

  it('narrows the list by state and words', () => {
    const rows = [
      row('a', { stage: 'A3.proposed' }, { customer: '고객 B', customer_request_id: 'REQ-B-1' }),
      row('b', { stage: 'A5', closed: true }, { customer: '고객 C', customer_request_id: 'REQ-C-9' }),
      row('c', { stage: 'A4', pending_replies: [pending()] }, { customer: '고객 B', customer_request_id: 'REQ-B-2' }),
    ]
    const ids = (filter: Parameters<typeof filterRows>[1], words = '') => filterRows(rows, filter, words, true).map((r) => r.intake.id).join()
    expect([ids('all'), ids('mine'), ids('open'), ids('done')]).toEqual(['a,b,c', 'a', 'a,c', 'b'])
    expect([ids('all', '고객 b'), ids('all', 'req-c'), ids('done', 'req-b')]).toEqual(['a,c', 'b', ''])
  })
})
