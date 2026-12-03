import { ApiError, getBlob, getFile, getJson, patchJson, postForm, postJson } from './client'
import type {
  HistoryCaseDetail,
  HistoryDocument,
  HistoryRecords,
  Intake,
  IntakeChunks,
  Matrix,
  Me,
  QaAnswer,
  QaChunk,
  QaModel,
  QaScope,
  WorkflowSummary,
  WorkflowView,
} from './types'

export const getMe = () => getJson<Me>('/api/v1/a-pipeline/me')

export const listWorkflows = async () =>
  (await getJson<{ workflows: WorkflowSummary[] }>('/api/v1/a-pipeline/workflows')).workflows

export const listIntakes = async (limit = 100) =>
  (await getJson<{ intakes: Intake[] }>(`/api/v1/rfqs?limit=${limit}`)).intakes

export const getIntake = (id: string) => getJson<Intake>(`/api/v1/rfqs/${id}`)

/** Every document of one RFQ as text chunks with source positions — the original shown beside the chatbot. */
export const getIntakeChunks = (id: string) => getJson<IntakeChunks>(`/api/v1/rfqs/${id}/chunks`)

export interface NewIntake {
  scope?: { company: string; division: string }
  rfq: File
  attachments: File[]
  customer: string
  customerRequestId: string
  customerRequestRev: string
  receivedAt: string // datetime-local value; empty means the server's current time
  replyDueAt?: string // datetime-local value; empty means no deadline was given
  note: string
}

export function createIntake(input: NewIntake) {
  const form = new FormData()
  form.append('rfq', input.rfq)
  if (input.scope) {
    form.append('company', input.scope.company)
    form.append('division', input.scope.division)
  }
  for (const file of input.attachments) form.append('attachments', file)
  const fields: [string, string][] = [
    ['customer', input.customer],
    ['customer_request_id', input.customerRequestId],
    ['customer_request_rev', input.customerRequestRev],
    ['note', input.note],
  ]
  // The server needs a timezone; a datetime-local value is the browser's local time.
  if (input.receivedAt) fields.push(['received_at', new Date(input.receivedAt).toISOString()])
  if (input.replyDueAt) fields.push(['reply_due_at', new Date(input.replyDueAt).toISOString()])
  for (const [key, value] of fields) if (value.trim()) form.append(key, value.trim())
  return postForm<Intake>('/api/v1/rfqs', form)
}

/** Enter, change or clear (null) the customer's reply deadline of a received RFQ. */
export const setReplyDue = (intakeId: string, replyDueAt: string | null) =>
  patchJson<Intake>(`/api/v1/rfqs/${intakeId}`, { reply_due_at: replyDueAt })

export const downloadDocument = (intakeId: string, documentId: string) =>
  getBlob(`/api/v1/rfqs/${intakeId}/documents/${documentId}`)

const workflowPath = (intakeId: string) => `/api/v1/rfqs/${intakeId}/a-pipeline`

/** The workflow of one RFQ, or null when its A pipeline has not been started. */
export async function getWorkflow(intakeId: string): Promise<WorkflowView | null> {
  try {
    return await getJson<WorkflowView>(workflowPath(intakeId))
  } catch (error) {
    if (error instanceof ApiError && error.code === 'workflow_missing') return null
    throw error
  }
}

export const startWorkflow = (intakeId: string, body: { company: string; division: string; drawing_ids: string[] }) =>
  postJson<WorkflowView>(workflowPath(intakeId), body)

export type WorkflowAction =
  | 'a2'
  | 'a2/review'
  | 'a3/propose'
  | 'a3/confirm'
  | 'a4/draft'
  | 'a4/submit'
  | 'a5'
  | 'a5/requery'
  | 'a5/decision'
  | 'a5/edit'

/** One step of the workflow. The server checks `expected_revision` and answers with the new state. */
export const runStep = (intakeId: string, action: WorkflowAction, revision: number, body: Record<string, unknown> = {}) =>
  postJson<WorkflowView>(`${workflowPath(intakeId)}/${action}`, { expected_revision: revision, ...body })

/** Requirement matrix of the latest A5 result (owner only; no model call). */
export const getMatrix = (intakeId: string) => getJson<Matrix>(`${workflowPath(intakeId)}/a5/matrix`)

/** Matrix and reply as an Excel or Word file; after approve_final the reply is the frozen text. */
export const exportReply = (intakeId: string, format: 'xlsx' | 'docx') =>
  getFile(`${workflowPath(intakeId)}/a5/export?format=${format}`)

export interface Question {
  company: string
  division: string
  question: string
  rfq_id?: string
  scope?: QaScope // history · rfq · both; rfq and both need rfq_id
  as_of?: string // ISO with timezone; empty means now (or a date written in the question)
  department?: string
}

/** 질의응답 — 고른 검색 범위에서만 찾아 근거 문장 번호로 답하고, 근거가 없으면 status 가 insufficient_evidence 다. */
export const askQuestion = (body: Question) => postJson<QaAnswer>('/api/v1/qa/ask', body)

/** 검색만 한다(모델을 부르지 않는다) — 이력 조각의 글 전체와 원문 위치를 받는다. */
export const searchEvidence = async (body: Question & { params?: { history?: { top_k?: number } } }) =>
  (await postJson<{ chunks: QaChunk[] }>('/api/v1/qa/retrieve', body)).chunks

export const getQaModel = () => getJson<QaModel>('/api/v1/qa/model')

// 과거 업무 이력 열람 — the index the chatbot cites, read only (no model call).

export interface CompanyScope {
  company: string
  division: string
}

const scopeQuery = (scope: CompanyScope, more: Record<string, string> = {}) =>
  new URLSearchParams({ company: scope.company, division: scope.division, ...more }).toString()

/** Every registered past case (customer, parts, dates, departments, documents) and company document. */
export const listHistory = (scope: CompanyScope) => getJson<HistoryRecords>(`/api/v1/history/records?${scopeQuery(scope)}`)

/** One past case with the whole text of its documents. */
export const getHistoryCase = (scope: CompanyScope, caseId: string) =>
  getJson<HistoryCaseDetail>(`/api/v1/history/cases/${encodeURIComponent(caseId)}?${scopeQuery(scope)}`)

/** The whole text of one registered document: a company document, or a case's document when `case_id` is given. */
export const getHistoryDocument = (scope: CompanyScope, ref: { doc_id: string; revision?: string; case_id?: string; as_of?: string }) =>
  getJson<HistoryDocument>(
    `/api/v1/history/document?${scopeQuery(scope, {
      doc_id: ref.doc_id,
      ...(ref.revision ? { revision: ref.revision } : {}),
      ...(ref.case_id ? { case_id: ref.case_id } : {}),
      ...(ref.as_of ? { as_of: ref.as_of } : {}),
    })}`,
  )
