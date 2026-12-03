// Response shapes of the backend (docs/openapi.json, docs/A_PIPELINE.md).

export type IntakeRole = 'rfq' | 'attachment'
export type IntakeFormat = 'markdown' | 'pdf' | 'docx' | 'xlsx' | 'hwp' | 'hwpx' | 'svg' | 'email'

export interface IntakeDocument {
  id: string
  filename: string
  media_type: string
  sha256: string
  size: number
  created_at: string
  ordinal: number
  role: IntakeRole
  file_format: IntakeFormat
}

export interface Intake {
  company?: string | null
  division?: string | null
  id: string
  status: 'received'
  customer: string | null
  customer_request_id: string | null
  customer_request_rev: string | null
  note: string
  received_at: string
  created_at: string
  documents: IntakeDocument[]
  notice: string
  /** The customer's reply deadline as the owner entered it (ISO, UTC); null when none was entered. */
  reply_due_at?: string | null
}

// GET /api/v1/rfqs/{id}/chunks — the original text of every document, in document order, with its position.

export interface IntakeChunk {
  document_id: string
  chunk: {
    chunk_id: string
    kind: 'paragraph' | 'list_item' | 'table_row' | string
    section: string[]
    text: string
    table_header?: string[] | null
  }
  origins: SourceOrigin[]
}

export interface IntakeDocumentChunks {
  document_id: string
  ordinal: number
  role: IntakeRole
  file_format: IntakeFormat
  filename: string
  status: 'processed' | 'skipped' | 'failed'
  reason: string | null
  detail: string
  title: string
  chunk_count: number
}

export interface IntakeChunks {
  intake_id: string
  documents: IntakeDocumentChunks[]
  chunks: IntakeChunk[]
  notice: string
}

export interface ScopeAccess {
  company: string
  division: string
  is_owner: boolean
  departments: string[]
  my_departments: string[]
}

export interface Me {
  actor: string
  scopes: ScopeAccess[]
}

export type Stage = 'A1' | 'A2' | 'A3.proposed' | 'A3.confirmed' | 'A4' | 'A5' | 'A5.requery'

export interface PendingReply {
  question_id: string
  point_id: string
  kind: 'customer' | 'prerequisite' | 'advisory'
  department: string
  requery_open: boolean
}

export interface WorkflowSummary {
  intake_id: string
  company: string
  division: string
  revision: number
  stage: Stage
  updated_at: string
  is_owner: boolean
  my_departments: string[]
  closed: boolean
  report_status: 'interim' | 'ready_for_review' | null
  owner_decision: string | null
  pending_replies: PendingReply[]
}

// ── A pipeline state (docs/A_PIPELINE.md). Owners receive OwnerView; department members a filtered view.

export interface SourceOrigin {
  kind: 'lines' | 'page' | 'cells' | 'paragraph' | 'table' | 'svg_node'
  lines?: string
  page?: number
  bbox?: number[]
  sheet?: string
  cells?: string
  paragraph?: number
  table?: number
  row?: number
  ordinal?: number
}

export interface Citation {
  chunk_id: string
  quote: string
  filename?: string
  section?: string[]
  origins?: SourceOrigin[]
}

export type RequirementKind = 'requirement' | 'drawing_identity' | 'drawing_review' | 'source_condition'

export interface Requirement {
  requirement_id: string
  text: string
  kind: RequirementKind
  response_required?: boolean
  drawing_review_references?: Citation[]
  citations: Citation[]
  conflict_ids: string[]
  source_requirement_ids?: string[]
}

export type PointKind = 'customer' | 'prerequisite' | 'advisory'

export interface ReviewPoint {
  customer_inquiry_contacts?: (Citation & { departments: string[] })[]
  point_id: string
  requirement_id: string
  kind: PointKind
  text: string
  reason: string
  source_requirement_ids?: string[]
  responsible_departments?: string[]
}

export interface RetrievedCase {
  evidence_id: string
  case_id: string
  text: string
  department?: string
  kind?: string
  doc_id?: string
  revision?: string
  locator?: string
}

export interface Question {
  question_id: string
  requirement_id: string
  question: string
  status: 'proposed' | 'confirmed'
  primary_department: string | null
  support_departments: string[]
  conditional_support_departments?: string[]
  review_points: ReviewPoint[]
  rationale?: string // owner only
  evidence_ids?: string[]
  retrieved_cases?: RetrievedCase[]
  confirmed_by?: string
}

export interface DraftSource {
  source_id: string
  kind: 'current_rfq' | 'company_document' | 'historical_reply' | string
  text?: string
  filename?: string
  origins?: SourceOrigin[]
  case_id?: string
  doc_id?: string
  revision?: string
  locator?: string
  title?: string
  rfq_named_reference?: boolean
  current_use?: 'eligible' | 'reference_only'
  use_label?: string
}

export interface Statement {
  text: string
  basis: 'customer_requirement' | 'company_document' | 'precedent'
  citations: { source_id: string; quote: string }[]
}

export interface Draft {
  question_id: string
  requirement_id: string
  question: string
  department: string
  status: 'draft'
  draft_text: string
  statements: Statement[]
  open_questions: string[]
  sources: DraftSource[]
  target_point_ids?: string[]
  point_id?: string
}

export interface Submission {
  question_id: string
  requirement_id: string
  department: string
  submitted_by: string
  submitted_at: string
  status: 'submitted'
  answer_status: 'answered' | 'needs_clarification'
  answer: string
  evidence_ids: string[]
  selected_sources: { source_id: string; use_label: string }[]
  target_point_ids?: string[]
}

export interface Requery {
  question_id: string
  department: string
  message: string
  requested_by: string
  at: string
  point_id?: string
  requirement_id?: string
  status?: 'open' | 'answered'
}

export type ItemStatus = 'verified' | 'pending' | 'needs_review' | 'conflict' | 'source_conflict' | 'unassigned'

export interface CustomerItem {
  requirement_id: string
  text: string
  status: ItemStatus
  question_ids: string[]
  point_ids: string[]
  source_conflict_ids: string[]
  released_claims: { claim_id: string; text: string; department: string }[]
}

export interface Reviewer {
  department: string
  status: 'answered' | 'partial' | 'unanswered' | 'uncertain' | 'pending'
  reason?: string
}

export interface ReportPoint {
  point_id: string
  question_id: string
  requirement_id: string
  kind: PointKind
  text: string
  status: string
  reviewers: Reviewer[]
  missing_departments: string[]
}

export interface RequeryTarget {
  requirement_id: string
  point_id: string
  question_id: string
  department: string
  message: string
  reason: string
}

export interface Clarification {
  requirement_id: string
  affected_requirement_ids: string[]
  source_requirement_ids: string[]
  citations: Record<string, Citation[]>
  message: string
}

export type OwnerOption = 'send_interim' | 'wait_for_replies' | 'approve_final'

/** The owner's rewrite of the generated draft (POST a5/edit). Warnings never block saving. */
export interface OwnerEdit {
  text: string
  edited_by: string
  warnings: string[]
  at: string
}

/** The text fixed at approve_final: the owner's rewrite when there is one, else the generated draft. */
export interface FinalReply {
  text: string
  sha256: string
  approved_by: string
  at: string
  edited: boolean
}

export interface Report {
  status: 'interim' | 'ready_for_review'
  customer_draft: string
  owner_options: OwnerOption[]
  owner_decision: { actor: string; decision: OwnerOption; at: string } | null
  customer_items?: CustomerItem[] // missing on reports made before the coverage review
  review_points?: ReportPoint[]
  requery_targets?: RequeryTarget[]
  customer_clarifications?: Clarification[]
  generated_revision?: number
  source_warnings?: SourceWarning[] // warnings that kept this result interim
  owner_edit?: OwnerEdit | null
  final_reply?: FinalReply
}

// GET a5/matrix — one row per customer requirement, the same rows the export files use.

export interface MatrixRow {
  requirement_id: string
  requirement: string
  citations: { filename: string; location: string; quote: string }[]
  departments: string[]
  replies: { department: string; status: Reviewer['status']; quotes: string[]; point_id: string }[]
  released: string[]
  status: ItemStatus
  status_label: string
  notes: string[]
}

export interface Matrix {
  intake_id: string
  revision: number
  report_status: string | null
  final: boolean
  rows: MatrixRow[]
}

export interface WorkflowEvent {
  revision: number
  action: string
  actor: string
  at: string
}

export interface ModelTrace {
  stage: string
  status: string
  attempt?: number
  duration_ms?: number
  usage?: { prompt_tokens?: number; completion_tokens?: number; total_tokens?: number }
}

export interface SourceWarning {
  document_id?: string | null
  filename?: string
  text?: string
  proposed_citation?: { quote?: string }
  review_options?: { citation: Citation; covered_by: string[]; drawing_reference: boolean }
  reason?: string
  code?: string
  detail?: string
}

export interface WorkflowView {
  intake_id: string
  company: string
  division: string
  revision: number
  stage: Stage
  updated_at: string
  questions: Question[]
  requirements: Requirement[]
  drafts: Draft[]
  submissions: Submission[]
  requeries: Requery[]
  // Owner only
  owner?: string
  drawing_ids?: string[]
  warnings?: SourceWarning[]
  a2_reviews?: { revision: number; actor: string; decision: 'covered' | 'drawing_reference'; requirement_id?: string | null; rationale: string; citation: Citation }[]
  events?: WorkflowEvent[]
  trace?: ModelTrace[]
  previous_reports?: Report[]
  submission_history?: Submission[]
  report?: Report | null
}

// B 파이프라인 · 질의응답 (POST /api/v1/qa/ask)

export type QaStatus = 'answered' | 'premise_conflict' | 'insufficient_evidence' | 'evidence_only' | 'needs_clarification'
/** 되묻기 후보 — 질문이 가리킨 과거 사례가 여럿일 때. question 은 그 사례로 다시 묻는 문장이다. */
export interface QaCandidate {
  case_id: string
  request: string
  label: string
  question: string
}
export type EvidenceKind = 'company_document' | 'historical_reply' | 'assignment' | 'current_rfq'
/** Where the chatbot searches: past work history only, the current RFQ only, or both (searched apart, answered together). */
export type QaScope = 'history' | 'rfq' | 'both'
/** Which of the two retrievers a piece of evidence came from. */
export type QaOrigin = 'current_rfq' | 'history'

export interface QaCitation {
  n: number
  evidence_id: string
  kind: EvidenceKind
  kind_label: string
  title: string
  doc_id: string
  revision: string
  case_id: string
  department: string
  place: string
  available_at: string
  effective_from: string | null
  effective_until: string | null
  quotes: string[]
  origin?: QaOrigin
  origin_label?: string
  contexts?: { quote: string; neighbours: { text: string; place: string; before: boolean; needed: boolean }[] }[]
  // Current-RFQ evidence only: the intake document, chunk and source position, so a screen can open the original there.
  document_id?: string
  filename?: string
  chunk_id?: string
  origins?: SourceOrigin[]
}

export interface QaFinding {
  text: string
  sentence_ids: string[]
  citations: number[]
  quotes: string[]
  origins?: QaOrigin[] // which sources this sentence of the answer rests on
}

export interface QaRetrieved {
  evidence_id: string
  kind: EvidenceKind
  kind_label: string
  title: string
  doc_id: string
  revision: string
  case_id: string
  place: string
  similarity: number | null
  text: string
  origin?: QaOrigin
  rank?: number | null
  pieces?: number
  /** The past case the question named, when this piece was searched for inside that case first. */
  case_focus?: string
}

export interface QaAnswer {
  question: string
  scope?: QaScope
  scope_label?: string
  /** The one piece of evidence the answer rests on most directly (citation number and the quoted sentence). */
  key_citation?: { n: number; quote: string } | null
  status: QaStatus
  answer: string
  findings: QaFinding[]
  citations: QaCitation[]
  /** status 가 needs_clarification 일 때 후보 과거 사례. */
  candidates?: QaCandidate[]
  notice: string | null
  interpretation: {
    language: 'ko' | 'en' | 'mixed'
    codes: string[]
    keywords: string[]
    topic: string
    as_of: string
    as_of_source: 'request' | 'question' | 'now'
    department: string | null
    rfq_id: string | null
    scope?: QaScope
    notes: string[]
  }
  retrieved: QaRetrieved[]
  /** Search parameters this answer used (top-k per source, RRF, chunking); shown as-is for tuning. */
  retrieval?: { scope: QaScope; top_k?: { history: number; rfq: number } }
  dropped: { text: string; reason: string }[]
  model: { provider: string; model: string; host: string; key_configured: boolean; calls: number }
  calls: { stage: string; status: string; duration_ms: number | null }[]
  timing_ms: { search_ms?: number; total_ms?: number }
}

/** POST /api/v1/qa/retrieve — search only, no model call. `members` are the registered pieces of one search hit. */
export interface QaChunk extends QaRetrieved {
  code_match?: string[]
  members: {
    evidence_id: string
    chunk_id: string
    document_id: string
    doc_id: string
    revision: string
    case_id: string
    place: string
    text: string
  }[]
}

export interface QaModel {
  provider: string
  model: string
  host: string
  json_mode: string
  key_configured: boolean
  external: boolean
}

// 과거 업무 이력 열람 (GET /api/v1/history/…) — the same index the chatbot cites, read only.

export interface HistoryDocumentRef {
  doc_id: string
  revision: string
  kind: 'assignment' | 'historical_reply' | 'company_document'
  kind_label: string
  title: string
  department: string
  /** The date written in the document's header (YYYY-MM-DD), else the day it became available. */
  date: string
  pieces: number
}

export interface HistoryCase {
  case_id: string
  /** The customer's request number that stands for the case; empty when the documents give none. */
  request: string
  /** The customer code of the request number (REQ-B-… → B). */
  customer: string
  parts: { part: string; revision: string }[]
  programs: string[]
  drawings: string[]
  received_on: string
  period_from: string
  period_to: string
  departments: string[]
  topics: string[]
  documents: HistoryDocumentRef[]
}

export interface HistoryCompanyDocument extends HistoryDocumentRef {
  scope_kind: 'company_wide' | 'specific' | 'unspecified'
  target: string
  effective_from: string | null
  effective_until: string | null
}

export interface HistoryRecords {
  company: string
  division: string
  as_of: string
  cases: HistoryCase[]
  documents: HistoryCompanyDocument[]
}

export interface HistoryDocument extends HistoryCompanyDocument {
  case_id: string
  source_name: string
  available_at: string
  /** The whole text in document order; `evidence_id` equals a chatbot citation's `evidence_id`. */
  texts: { evidence_id: string; section: string; place: string; piece: string; text: string }[]
}

export interface HistoryCaseDetail {
  case: HistoryCase
  documents: HistoryDocument[]
}
