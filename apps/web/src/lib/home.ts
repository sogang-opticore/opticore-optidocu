// The main page: what is in progress and what is due soon (meeting of 11/30 — no other number tiles).
import { stageLabel, type IntakeRow } from './format'

export interface NextStep {
  text: string
  /** True when the signed-in person is the one to act. */
  mine: boolean
}

/** The next thing to do on an RFQ, as seen by its owner or by a department member. */
export function nextStep(row: IntakeRow, owner: boolean): NextStep {
  const flow = row.workflow
  if (flow?.closed) return { text: '최종 승인', mine: false }
  const pending = flow?.pending_replies ?? []
  const requeries = pending.filter((p) => p.requery_open).length
  if (!owner) {
    if (!pending.length) return { text: '회신 완료', mine: false }
    return { text: requeries ? `재질의 회신 ${requeries}건` : `회신 ${pending.length}건 작성`, mine: true }
  }
  if (!flow) return { text: '검토 시작', mine: true }
  switch (flow.stage) {
    case 'A1':
      return { text: '고객 요구 추출', mine: true }
    case 'A2':
      return { text: '부서 배정 제안', mine: true }
    case 'A3.proposed':
      return { text: '배정 확인 · 확정', mine: true }
    case 'A3.confirmed':
    case 'A4':
      return pending.length ? { text: `부서 회신 ${pending.length}건 대기`, mine: false } : { text: '회신 취합', mine: true }
    case 'A5.requery':
      return { text: `재질의 ${requeries || pending.length}건 대기`, mine: false }
    case 'A5':
      return { text: flow.report_status === 'ready_for_review' ? '최종 승인' : '회신 검토 · 결정', mine: true }
    default:
      return { text: stageLabel(flow.stage), mine: false }
  }
}

/** RFQs not finished yet: the ones waiting for this person first, then the latest. */
export function openRows(rows: IntakeRow[], owner: boolean): IntakeRow[] {
  return rows
    .filter((row) => !row.workflow?.closed)
    .sort(
      (a, b) =>
        Number(nextStep(b, owner).mine) - Number(nextStep(a, owner).mine) ||
        b.intake.received_at.localeCompare(a.intake.received_at),
    )
}

const DAY = 24 * 60 * 60 * 1000
const dateOf = (time: number) => {
  const d = new Date(time)
  return Date.UTC(d.getFullYear(), d.getMonth(), d.getDate())
}

/** Days from today to the deadline by calendar date: 0 today, negative when it has passed. */
export const daysLeft = (due: string, now: Date): number => Math.round((dateOf(Date.parse(due)) - dateOf(now.getTime())) / DAY)

export const dday = (days: number): string => (days === 0 ? 'D-DAY' : days > 0 ? `D-${days}` : `D+${-days}`)

/** An ISO time as the value of a datetime-local input (the browser's local time); empty for no time. */
export function localInput(iso: string | null | undefined): string {
  if (!iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return ''
  const two = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())}T${two(d.getHours())}:${two(d.getMinutes())}`
}

/** Open RFQs with a reply deadline, the nearest first. */
export function dueRows(rows: IntakeRow[], now: Date): { row: IntakeRow; days: number }[] {
  return rows
    .filter((row) => !row.workflow?.closed)
    .flatMap((row) => (row.intake.reply_due_at ? [{ row, days: daysLeft(row.intake.reply_due_at, now) }] : []))
    .sort((a, b) => a.days - b.days || a.row.intake.received_at.localeCompare(b.row.intake.received_at))
}

export type ListFilter = 'all' | 'mine' | 'open' | 'done'

/** The RFQ list below the two boxes: narrowed by state and by words in the customer, request number or file names. */
export function filterRows(rows: IntakeRow[], filter: ListFilter, words: string, owner: boolean): IntakeRow[] {
  const needles = words.toLowerCase().split(/\s+/).filter(Boolean)
  return rows.filter((row) => {
    const closed = Boolean(row.workflow?.closed)
    if (filter === 'done' && !closed) return false
    if (filter === 'open' && closed) return false
    if (filter === 'mine' && !nextStep(row, owner).mine) return false
    const { customer, customer_request_id, documents } = row.intake
    const text = [customer, customer_request_id, ...documents.map((d) => d.filename)].join(' ').toLowerCase()
    return needles.every((word) => text.includes(word))
  })
}
