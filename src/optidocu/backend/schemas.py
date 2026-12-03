"""HTTP request/response contracts around the unchanged shared AI models."""
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from optidocu.contracts.common import SHA256, Stage
from optidocu.contracts.documents import Chunk
from optidocu.contracts.results import PacketResult


def _timestamp(value: str) -> str:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("Response timestamps must include a timezone")
    return value


# Preserve the service's existing +00:00 representation instead of rewriting it
# to Z during serialization, while exposing date-time in OpenAPI.
Timestamp = Annotated[str, AfterValidator(_timestamp), Field(json_schema_extra={"format": "date-time"})]
Digest = Annotated[str, Field(pattern=SHA256)]
RunStatus = Literal["queued", "running", "succeeded", "failed"]
StepStatus = Literal["queued", "running", "succeeded", "failed", "skipped"]


class RequestModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CreateRun(RequestModel):
    case_key: str = Field(pattern=r"^D0[1-8]$")
    stage: Stage = "intake"
    previous_run_id: UUID | None = None
    upload_ids: list[UUID] = Field(default_factory=list, max_length=100)
    mode: Literal["stub"] = "stub"


class UpdateIntake(RequestModel):
    """Change what the owner knows about a received RFQ. `null` clears the deadline."""

    reply_due_at: datetime | None = Field(description="고객 회신 기한(시간대 포함). null 이면 지운다")


class SaveReview(RequestModel):
    expected_revision: int = Field(ge=0)
    draft_text: str = Field(min_length=1, max_length=100_000)
    notes: str = Field(default="", max_length=10_000)


class ResponseModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ErrorDetail(ResponseModel):
    code: str
    stage: str | None
    message: str


class ErrorEnvelope(ResponseModel):
    error: ErrorDetail


class StepErrorDetail(ResponseModel):
    """Pipeline failures already identify their stage in the enclosing step."""

    code: str
    message: str


class HealthResponse(ResponseModel):
    status: Literal["ok"]
    mode: Literal["stub"]


class CaseSummary(ResponseModel):
    case_key: str = Field(pattern=r"^D0[1-8]$")
    split: Literal["development"]
    request_id: str
    stages: list[Stage]


class CasesResponse(ResponseModel):
    cases: list[CaseSummary]


class DocumentResponse(ResponseModel):
    id: UUID
    filename: str
    media_type: str
    sha256: Digest
    size: int = Field(ge=0)
    created_at: Timestamp


class RunResponse(ResponseModel):
    """The 202 accepted-run payload; it intentionally contains no steps yet."""

    id: UUID
    case_key: str = Field(pattern=r"^D0[1-8]$")
    stage: Stage
    status: RunStatus
    mode: Literal["stub"]
    dataset_version: str
    packet_sha256: Digest
    input_sha256: Digest
    config_sha256: Digest
    previous_run_id: UUID | None
    created_at: Timestamp
    started_at: Timestamp | None
    finished_at: Timestamp | None
    error: ErrorDetail | None
    notice: str


class StepResponse(ResponseModel):
    name: str
    ordinal: int = Field(ge=1)
    status: StepStatus
    input_sha256: Digest | None
    output_sha256: Digest | None
    started_at: Timestamp | None
    finished_at: Timestamp | None
    error: ErrorDetail | StepErrorDetail | None


class RunDetailResponse(RunResponse):
    steps: list[StepResponse]


class ResultResponse(ResponseModel):
    run_id: UUID
    mode: Literal["stub"]
    result: PacketResult
    sha256: Digest


class RunDocumentResponse(DocumentResponse):
    source_key: str
    source_path: str


class RunDocumentsResponse(ResponseModel):
    documents: list[RunDocumentResponse]


class ReviewContent(ResponseModel):
    draft_text: str
    notes: str


class ReviewResponse(ResponseModel):
    run_id: UUID
    revision: int = Field(ge=0)
    content: ReviewContent | None
    created_at: Timestamp | None


IntakeRole = Literal["rfq", "attachment"]
IntakeFormat = Literal["markdown", "pdf", "docx", "xlsx", "svg", "email", "hwp", "hwpx"]  # formats.FORMATS


class IntakeDocumentResponse(DocumentResponse):
    ordinal: int = Field(ge=1)
    role: IntakeRole
    file_format: IntakeFormat


class RfqIntakeResponse(ResponseModel):
    """A received RFQ. It is stored only; no analysis run is created from it."""

    id: UUID
    status: Literal["received"]
    company: str | None = None
    division: str | None = None
    customer: str | None
    customer_request_id: str | None
    customer_request_rev: str | None
    note: str
    received_at: Timestamp
    reply_due_at: Timestamp | None = None   # 고객 회신 기한 — 주관 담당이 적은 값(없으면 null)
    created_at: Timestamp
    documents: list[IntakeDocumentResponse]
    notice: str


class RfqIntakesResponse(ResponseModel):
    intakes: list[RfqIntakeResponse]


class SourceOrigin(ResponseModel):
    """Where a chunk came from in the uploaded file: Markdown lines, a PDF page box, Excel cells,
    or a Word paragraph / table row (Word has no fixed pages, so its position is counted in the body)."""

    kind: Literal["lines", "page", "cells", "paragraph", "table"]
    lines: str | None = None
    page: int | None = Field(default=None, ge=1)
    bbox: list[float] | None = Field(default=None, min_length=4, max_length=4)
    sheet: str | None = None
    cells: str | None = None
    paragraph: int | None = Field(default=None, ge=1)
    table: int | None = Field(default=None, ge=1)
    row: int | None = Field(default=None, ge=1)


class IntakeChunk(ResponseModel):
    document_id: UUID
    chunk: Chunk
    origins: list[SourceOrigin]


class IntakeDocumentChunks(ResponseModel):
    document_id: UUID
    ordinal: int = Field(ge=1)
    role: IntakeRole
    file_format: IntakeFormat
    filename: str
    status: Literal["processed", "skipped", "failed"]
    reason: str | None
    detail: str
    title: str
    header: dict[str, str]
    units: list[str]
    chunk_count: int = Field(ge=0)
    referenced: bool | None   # attachments only: does another file of the intake mention or link it


class IntakeRelation(ResponseModel):
    kind: Literal["link", "filename_mention", "mentioned_not_uploaded"]
    from_document_id: UUID
    chunk_id: str
    to_document_id: UUID | None
    matched: str


class IntakeDiagnostic(ResponseModel):
    document_id: UUID
    code: str
    origin: SourceOrigin | None
    detail: str


class DrawingTextNode(ResponseModel):
    ordinal: int = Field(ge=1)          # A1 의 `#svg-<n>` 조각 ID 와 같은 번호
    tag: Literal["title", "text", "desc"]
    text: str
    x: float | None
    y: float | None


class IntakeDrawingResponse(ResponseModel):
    """SVG 도면의 PNG 미리보기 정보와 글자 노드 좌표 — 미리보기 바이트는 `.../drawing.png`."""

    document_id: UUID
    filename: str
    source_sha256: str
    renderer: str
    width: int = Field(ge=1)
    height: int = Field(ge=1)
    png_sha256: str
    png_path: str
    text_nodes: list[DrawingTextNode]


class IntakeChunksResponse(ResponseModel):
    intake_id: UUID
    loader_version: str
    contract_version: str
    documents: list[IntakeDocumentChunks]
    chunks: list[IntakeChunk]
    relations: list[IntakeRelation]
    diagnostics: list[IntakeDiagnostic]
    notice: str
