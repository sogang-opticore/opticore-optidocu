"""문서 처리(1.1.2)가 내보내는 문서 정보 · 조각(청크)의 공통 구조 — 0.2.

1.1.1 기본 개발(공통 구조 · 형식 검사)의 문서 · 조각 부분이다. 칸 이름 · 타입이 바뀌면
1.1.2 쪽은 `optidocu.ingestion.to_contract` 한 곳만 고친다. 판 번호 · 어휘 · 시각은 `common.py` 한 곳에 있다.

- 문서 키 = world_id + doc_id + doc_revision (데이터 manifests/README 의 문서 키 · 정본은 패킷)
- 원문 위치 = 줄 범위 `L13` · `L13-L14` (1부터 · 편집기 줄 번호와 같다)
- 조각 ID = `<world_id>/<doc_id>/<doc_revision>#<원문 위치>` — 입력이 같으면 ID 도 같다
- 시각은 +09:00(KST)이 붙은 값만 받는다(데이터는 모두 +09:00)
- 판 번호는 0.x — 칸을 바꾸면 판을 올리고, 이 구조를 쓰는 담당 전원이 확인한 뒤 한 번에 바꾼다
- 0.2: 판 번호 · 어휘를 common.py 로 옮기고 묶음 맨 위에 `contract_type`("chunk_set")을 더했다(검사 명령이 파일 종류를 안다)
- 0.2 팀원 리뷰 반영(2026-11-16 · PR #5 병합 뒤 같은 가지의 보완 커밋): 진단(`diagnostics`) · 효력 기간의 뜻(`effective_status`) ·
  문단 상한(`max_chars`)을 선택 칸으로 더했다 — 비었거나 기본값이면 JSON 에 쓰지 않는다(그 전 결과와 바이트가 같다).
  판은 0.2 그대로다 — 0.3 으로 올릴지는 쓰는 담당 전원이 정한다(README 「결정」 Q7)
- 조각의 `text` 는 **검색용 글**이다(표 머리행 덧붙임 · 링크 이름만 남기기 같은 변환이 든다). 원문 인용은 `locator` 의 원문 줄이다
  (`optidocu.ingestion.build.source_lines`). 검사 명령 `--root` 는 같은 판의 로더로 원문에서 다시 지어 견준다.
"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import Field, model_serializer, model_validator

from optidocu.contracts.common import (
    CONTRACT_VERSION,
    DATA_PATH,
    SHA256,
    ChunkKind,
    ContractVersion,
    DiagnosticCode,
    EffectStatus,
    FailureReason,
    Frozen,
    HeaderForm,
    KstDatetime,
    Media,
    SkipReason,
    Stage,
    check_effect_status,
    drop_defaults,
)

__all__ = [
    "CONTRACT_VERSION", "ChunkKind", "DiagnosticCode", "FailureReason", "HeaderForm", "KstDatetime", "Media", "SkipReason",
    "Stage", "DocRef", "LineSpan", "DocumentMeta", "Chunk", "LoadFailure", "SkippedDocument", "Diagnostic", "ChunkSet",
]

_LINES = re.compile(r"^L(\d+)(?:-L(\d+))?$")


class DocRef(Frozen):
    """문서 참조 — 어느 세계의 어느 문서 · 어느 개정인가."""

    world_id: str = Field(pattern=r"^[A-Z][A-Z0-9-]*$")
    doc_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9-]*$")
    doc_revision: str = Field(pattern=r"^[A-Za-z0-9.]+$")

    @property
    def key(self) -> str:
        return f"{self.world_id}/{self.doc_id}/{self.doc_revision}"

    @classmethod
    def parse(cls, key: str) -> DocRef:
        world_id, doc_id, doc_revision = key.split("/")
        return cls(world_id=world_id, doc_id=doc_id, doc_revision=doc_revision)


class LineSpan(Frozen):
    """원문 위치 — 줄 범위. PDF 쪽 · Excel 시트/셀(1.1.3)은 kind 를 더한 갈래로 같은 자리(Chunk.locator)에 넣는다."""

    kind: Literal["lines"] = "lines"
    start: int = Field(ge=1)
    end: int = Field(ge=1)

    @model_validator(mode="after")
    def _order(self) -> LineSpan:
        if self.end < self.start:
            raise ValueError(f"줄 범위가 거꾸로다: L{self.start}-L{self.end}")
        return self

    def __str__(self) -> str:
        return f"L{self.start}" if self.start == self.end else f"L{self.start}-L{self.end}"

    @classmethod
    def parse(cls, text: str) -> LineSpan:
        m = _LINES.match(text)
        if not m:
            raise ValueError(f"원문 위치 꼴이 아니다(L13 · L13-L14): {text!r}")
        start = int(m.group(1))
        return cls(start=start, end=int(m.group(2) or start))


class DocumentMeta(Frozen):
    """문서 정보 — 패킷의 문서 한 건 + 머리말. 머리말은 조각이 아니라 여기에 남는다."""

    doc: DocRef
    path: str = Field(pattern=DATA_PATH)
    sha256: str = Field(pattern=SHA256)
    media: Media
    title: str = ""
    header_form: HeaderForm = "none"
    header: dict[str, str] = Field(default_factory=dict)
    header_end_line: int = Field(default=0, ge=0)
    target: str | None = None
    available_at: KstDatetime
    effective_from: KstDatetime | None = None
    effective_until: KstDatetime | None = None
    effective_status: EffectStatus | None = None       # 비면 날짜로 뜻을 정한다(common.EffectStatus) · JSON 에 쓰지 않는다

    @model_serializer(mode="wrap")
    def _omit_new_defaults(self, handler):
        return drop_defaults(handler(self), self, ("effective_status",))

    @model_validator(mode="after")
    def _consistent(self) -> DocumentMeta:
        check_effect_status(self.effective_from, self.effective_until, self.effective_status)
        return self


class Chunk(Frozen):
    """조각 — 검색 · RAG 와 LLM 단계가 쓰는 한 덩어리. 모든 조각이 원문 위치를 갖는다."""

    chunk_id: str
    doc: DocRef
    locator: LineSpan
    kind: ChunkKind
    section: list[str] = Field(default_factory=list)
    text: str = Field(min_length=1)
    table_header: list[str] | None = None
    refs: list[str] = Field(default_factory=list)
    target: str | None = None
    effective_from: KstDatetime | None = None
    effective_until: KstDatetime | None = None
    effective_status: EffectStatus | None = None       # 문서 정보의 사본 · 비면 JSON 에 쓰지 않는다

    @model_serializer(mode="wrap")
    def _omit_new_defaults(self, handler):
        return drop_defaults(handler(self), self, ("effective_status",))

    @model_validator(mode="after")
    def _consistent(self) -> Chunk:
        want = f"{self.doc.key}#{self.locator}"
        if self.chunk_id != want:
            raise ValueError(f"조각 ID 가 문서 참조 · 원문 위치와 다르다: {self.chunk_id!r} ≠ {want!r}")
        if self.kind == "table_row":
            if not self.table_header:
                raise ValueError("표 행 조각에는 머리행(table_header)이 있어야 한다")
            if self.locator.start != self.locator.end:
                raise ValueError("표 행 조각은 한 줄이다")
        elif self.table_header is not None:
            raise ValueError("표 행이 아닌 조각에는 머리행을 두지 않는다")
        check_effect_status(self.effective_from, self.effective_until, self.effective_status)
        return self

    @classmethod
    def make(cls, doc: DocRef, locator: LineSpan, **fields: object) -> Chunk:
        return cls(chunk_id=f"{doc.key}#{locator}", doc=doc, locator=locator, **fields)


class LoadFailure(Frozen):
    """읽지 못했거나 읽지 않은 문서 — 조용히 빠뜨리지 않고 사유와 함께 남긴다."""

    path: str
    doc: DocRef | None = None
    reason: FailureReason
    detail: str = ""


class SkippedDocument(Frozen):
    """읽고 지문까지 확인했지만 이번 판에서 조각을 만들지 않은 문서 — 실패가 아니다."""

    path: str
    doc: DocRef
    reason: SkipReason
    detail: str = ""


class Diagnostic(Frozen):
    """진단 하나 — 실패는 아니지만 사람이 확인할 자리. 원문은 버리지 않았다(본문 · 조각에 남아 있다).

    어느 문서의 어느 줄(없으면 문서 전체)에서 무엇(code)이 왜(detail) 걸렸나. 팀원 리뷰(2026-11-16)의 「모호하면 원문을
    본문에 보존하고 진단을 남긴다」를 담는 자리다.
    """

    path: str = Field(pattern=DATA_PATH)
    doc: DocRef
    code: DiagnosticCode
    locator: LineSpan | None = None
    detail: str = ""


DEFAULT_MAX_CHARS = 800      # 문단 조각 상한의 기본값 — optidocu.ingestion.splitter.MAX_CHARS 와 같다(시험이 잰다)


class ChunkSet(Frozen):
    """한 패킷(사례 · 판단 시점)의 문서 처리 결과 — 1.1.5 색인과 1.3.4 연결에 넘기는 단위."""

    contract_version: ContractVersion = CONTRACT_VERSION
    contract_type: Literal["chunk_set"] = "chunk_set"
    dataset_version: str = Field(min_length=1)
    packet_id: str = Field(min_length=1)
    packet_sha256: str = Field(pattern=SHA256)
    world_id: str
    request_id: str
    request_rev: str
    stage: Stage
    as_of: KstDatetime
    max_chars: int = Field(default=DEFAULT_MAX_CHARS, ge=1)   # 이 묶음을 지은 문단 상한(--max-chars) — 다시 지어 견줄 때 쓴다
    documents: list[DocumentMeta]
    chunks: list[Chunk]
    skipped: list[SkippedDocument] = Field(default_factory=list)
    failures: list[LoadFailure] = Field(default_factory=list)
    diagnostics: list[Diagnostic] = Field(default_factory=list)

    @model_serializer(mode="wrap")
    def _omit_new_defaults(self, handler):
        return drop_defaults(handler(self), self, ("max_chars", "diagnostics"))

    @model_validator(mode="after")
    def _links(self) -> ChunkSet:
        ids = [c.chunk_id for c in self.chunks]
        if len(ids) != len(set(ids)):
            raise ValueError("조각 ID 가 겹친다")
        keys = [d.doc.key for d in self.documents]
        if len(keys) != len(set(keys)):
            raise ValueError("문서 정보의 문서 키가 겹친다")
        known = set(keys)
        stray = sorted({c.doc.key for c in self.chunks} - known)
        if stray:
            raise ValueError(f"문서 정보에 없는 문서의 조각: {stray[:3]}")
        stray = sorted({s.doc.key for s in self.skipped} - known)
        if stray:
            raise ValueError(f"문서 정보에 없는 건너뜀 문서: {stray[:3]}")
        failed = sorted({f.doc.key for f in self.failures if f.doc} & known)
        if failed:
            raise ValueError(f"실패한 문서가 문서 정보에도 있다: {failed[:3]}")
        stray = sorted({d.doc.key for d in self.diagnostics} - known)
        if stray:
            raise ValueError(f"문서 정보에 없는 문서의 진단: {stray[:3]}")
        return self
