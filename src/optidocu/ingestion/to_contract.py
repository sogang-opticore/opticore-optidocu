"""임시 구조 → 공통 구조(optidocu.contracts.documents) 바꿔 끼우기 — 이 모듈 한 곳만.

공통 구조(1.1.1)의 칸 이름 · 꼴이 바뀌면 이 파일만 고친다. packet · header · splitter 는 공통 구조를 모른다.
효력 · 대상은 문서 정보와 조각 둘 다에 싣는다 — 뒤 단계가 조각만 보고도 거를 수 있게(판정은 하지 않는다).
효력 기간의 뜻(effective_status)은 비워 둔다 — 패킷의 효력 칸이 null 이면 「별도 효력 기간 없음」(unbounded)이고
패킷은 「미상」을 적지 않는다. 미상(unknown)은 기간을 읽지 못하는 입력(1.1.3 이후 업로드 등)의 로더가 밝혀 적는다.
"""

from __future__ import annotations

from optidocu.contracts.documents import (
    Chunk,
    ChunkSet,
    Diagnostic,
    DocRef,
    DocumentMeta,
    LineSpan,
    LoadFailure,
    SkippedDocument,
)
from optidocu.ingestion.header import Header
from optidocu.ingestion.packet import Entry, Loaded, Packet, Problem
from optidocu.ingestion.splitter import Piece


def doc_ref(entry: Entry) -> DocRef:
    return DocRef(world_id=entry.world_id, doc_id=entry.doc_id, doc_revision=entry.doc_revision)


def document_meta(loaded: Loaded, header: Header | None) -> DocumentMeta:
    e, h = loaded.entry, header or Header()
    return DocumentMeta(
        doc=doc_ref(e), path=e.path, sha256=e.sha256, media=loaded.media, title=h.title, header_form=h.form,
        header=dict(h.fields), header_end_line=h.end_line, target=h.target, available_at=e.available_at,
        effective_from=e.effective_from, effective_until=e.effective_until,
    )


def chunk(meta: DocumentMeta, piece: Piece) -> Chunk:
    return Chunk.make(
        meta.doc, LineSpan(start=piece.start, end=piece.end), kind=piece.kind, section=list(piece.section),
        text=piece.text, table_header=list(piece.table_header) if piece.table_header is not None else None,
        refs=list(piece.refs), target=meta.target, effective_from=meta.effective_from,
        effective_until=meta.effective_until, effective_status=meta.effective_status,
    )


def failure(problem: Problem) -> LoadFailure:
    return LoadFailure(path=problem.entry.path, doc=doc_ref(problem.entry), reason=problem.reason, detail=problem.detail)


def skipped(loaded: Loaded, reason: str, detail: str) -> SkippedDocument:
    return SkippedDocument(path=loaded.entry.path, doc=doc_ref(loaded.entry), reason=reason, detail=detail)


def diagnostic(meta: DocumentMeta, code: str, start: int | None, end: int | None, detail: str) -> Diagnostic:
    locator = LineSpan(start=start, end=end) if start else None
    return Diagnostic(path=meta.path, doc=meta.doc, code=code, locator=locator, detail=detail)


def chunk_set(packet: Packet, documents: list[DocumentMeta], chunks: list[Chunk],
              skipped_docs: list[SkippedDocument], failures: list[LoadFailure],
              diagnostics: list[Diagnostic] | None = None, max_chars: int | None = None) -> ChunkSet:
    extra = {} if max_chars is None else {"max_chars": max_chars}
    return ChunkSet(
        dataset_version=packet.dataset_version, packet_id=packet.packet_id, packet_sha256=packet.sha256,
        world_id=packet.world_id, request_id=packet.request_id, request_rev=packet.request_rev, stage=packet.stage,
        as_of=packet.as_of, documents=documents, chunks=chunks, skipped=skipped_docs, failures=failures,
        diagnostics=diagnostics or [], **extra,
    )
