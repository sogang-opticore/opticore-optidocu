// Response shapes of the backend (docs/openapi.json, docs/A_PIPELINE.md).

export type IntakeRole = 'rfq' | 'attachment'
export type IntakeFormat = 'markdown' | 'pdf' | 'docx' | 'xlsx' | 'svg' | 'email'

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

// The per-RFQ workflow state. Owners receive the extra fields; stage screens add detailed types later.
export interface WorkflowView {
  intake_id: string
  company: string
  division: string
  revision: number
  stage: Stage
  updated_at: string
  questions: unknown[]
  requirements: unknown[]
  drafts: unknown[]
  submissions: unknown[]
  requeries: unknown[]
  owner?: string
  drawing_ids?: string[]
  report?: Record<string, unknown> | null
}
